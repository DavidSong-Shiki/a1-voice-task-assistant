"""Test text-command dispatch and structured assignment with mocked analyzer transport.
The pilot fixture, TextDirectory fake and temporary budget ledger isolate each setup.
No real model, ASR, enterprise data, secret or network is used. Text commands
never upload audio or run ASR/local rules; exact assignments never call the analyzer.
Ambiguity must require review, and uncertain provider outcomes must never be retried.
"""
import asyncio, hashlib, json, time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import httpx, pytest

from test_personal_pilot import pilot
from test_leader_console import ok

L = '/api/v1/leader'
P = '/api/v1/demo-mvp'
CHINA = timezone(timedelta(hours=8))


def now_iso():
    """Return an aware UTC entry timestamp for a text command."""
    return datetime.now(timezone.utc).isoformat()


def text_plan(text, *, category='execution', speech_act='direct',
              task_text='完成合成检查', assignee='宋政良', department=None,
              due_text=None, no_due=False, needs_attention=False, missing_fields=None):
    """Build one synthetic model action with configurable identity, deadline and review fields."""
    return {'schema_version': 'workbench.1', 'needs_attention': needs_attention,
            'actions': [{'category': category, 'speech_act': speech_act,
                         'task_text': task_text, 'assignee_mention': assignee,
                         'department_mention': department, 'due_text': due_text,
                         'no_due': no_due, 'target_task_hint': None,
                         'missing_fields': missing_fields or [], 'evidence': [text]}]}


class TextDirectory:
    """Provide a deterministic directory fake with a duplicate-name ambiguity for dispatch tests."""
    evidence_kind = 'dingtalk_readonly'
    def __init__(self, corp):
        """Bind the fake directory to the pilot organization."""
        self.organization_id = corp
    async def children(self, parent):
        """Return synthetic departments only beneath the directory root."""
        if parent != '1':
            return []
        return [{'dept_id': 2, 'parent_id': 1, 'name': '安装部'},
                {'dept_id': 3, 'parent_id': 1, 'name': '采购部'},
                {'dept_id': 4, 'parent_id': 1, 'name': '仓储部'}]
    async def members(self, department, cursor):
        """Return one page of synthetic department members, including duplicate warehouse names."""
        people = {'2': [{'userid': 'song-zl', 'name': '宋政良'}],
                  '3': [{'userid': 'li-xf', 'name': '李晓峰'}],
                  '4': [{'userid': 'wang-a', 'name': '王志明'},
                        {'userid': 'wang-b', 'name': '王志明'}]}
        return {'list': people.get(department, []), 'has_more': False}


def setup_text(pilot, tmp_path, *, plan_factory=None, failure=None, usage=None,
               with_analyzer=True):
    """Build a pilot app with a fake directory, isolated budget and optional mocked analyzer."""
    from app import demo_mvp as m, live_model_budget as budget
    from app.enterprise_directory import authorize_all, sync
    from app.personal_policy import scope_hash
    from app.live_model import STAGE, LiveAnalyzer
    authorize_all(authorization_ref='synthetic:fake-formal-directory', synthetic=False)
    asyncio.run(sync(TextDirectory(pilot.cfg['organization_id'])))
    folder = tmp_path / 'live-private'
    folder.mkdir(mode=0o700)
    key = folder / 'fake-key.raw'
    key.write_text('SYNTHETIC-KEY-NOT-A-CREDENTIAL')
    key.chmod(0o600)
    budget_state = tmp_path / 'budget-state'
    budget_state.mkdir(mode=0o700)
    (budget_state / 'data').mkdir(mode=0o700)
    at = datetime.now(timezone.utc)
    cfg = {'version': 2, 'enabled': True, 'mode': 'live_deepseek_transcript',
           'stage_id': STAGE, 'authorization_ref': 'synthetic:test-grant',
           'account_ref': 'TEST-ACCOUNT-OPAQUE',
           'owner_scope_sha256': scope_hash(pilot.cfg),
           'authorized_after': (at - timedelta(seconds=5)).isoformat(),
           'pricing_verified_at': (at - timedelta(seconds=10)).isoformat(),
           'pricing_valid_until': (at + timedelta(hours=1)).isoformat(),
           'pricing_ref': 'official-pricing-20261028-synthetic',
           'asr_socket': '/run/asr/service.sock', 'api_key_file': str(key),
           'budget_state_dir': str(budget_state)}
    profile = folder / 'live.json'
    profile.write_text(json.dumps(cfg))
    profile.chmod(0o600)
    budget.initialize(budget.path(budget_state), cfg)
    from app.live_enable_checkpoint import create
    create(cfg, enabled_after=at.isoformat(), enable_ref='synthetic:explicit-enable')
    calls = []
    def provider(req):
        """Validate the model wire request and return a synthetic plan or configured timeout."""
        assert str(req.url) == 'https://api.deepseek.com/chat/completions' and req.method == 'POST'
        body = json.loads(req.content)
        text = json.loads(body['messages'][-1]['content'])['text']
        calls.append(body)
        assert body['model'] == 'deepseek-flash' and body['thinking'] == {'type': 'disabled'}
        assert body['stream'] is False
        if failure == 'timeout':
            raise httpx.ReadTimeout('SYNTHETIC-PRIVATE-DO-NOT-EXPOSE')
        plan = (plan_factory or (lambda t: text_plan(t)))(text)
        return httpx.Response(200, json={'model': 'deepseek-flash',
            'usage': usage or {'prompt_tokens': 100, 'completion_tokens': 200, 'total_tokens': 300},
            'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(plan, ensure_ascii=False)}}]})
    analyzer = LiveAnalyzer(profile, pilot.state, transport=httpx.MockTransport(provider)) if with_analyzer else None
    pilot.app = m.build_app(instance_id=m.settings.instance_id, personal_code_resolver=pilot.resolver,
                            recording_analyzer=analyzer)
    return {'c': pilot.login()[0], 'cfg': cfg, 'analyzer': analyzer, 'calls': calls,
            'budget_file': budget.path(budget_state), 'profile': profile}


def setup_directory(pilot):
    """Build a directory-backed pilot app without an analyzer for exact-assignment tests."""
    from app import demo_mvp as m
    from app.enterprise_directory import authorize_all, sync
    authorize_all(authorization_ref='synthetic:fake-formal-directory', synthetic=False)
    asyncio.run(sync(TextDirectory(pilot.cfg['organization_id'])))
    pilot.app = m.build_app(instance_id=m.settings.instance_id, personal_code_resolver=pilot.resolver)
    c = pilot.login()[0]
    return {'c': c, 'people': ok(c.get(L + '/employees'))}


def post_text(c, text, *, key=None, entered_at=None):
    """Post a text command with an entry time and idempotency key; return its receipt."""
    return ok(c.post(L + '/text-commands', json={
        'text': text, 'entered_at': entered_at or now_iso(),
        'idempotency_key': key or uuid4().hex}))


def final_text(c, r):
    """Fetch the durable receipt for a previously submitted text command."""
    return ok(c.get(L + '/text-commands/' + r['id']))


def test_text_dispatches_with_live_model_and_skips_asr_local_rules(pilot, tmp_path):
    """Mocked model text dispatch must save one task without audio, local parsing or external delivery."""
    lab = setup_text(pilot, tmp_path)
    c = lab['c']
    r = final_text(c, post_text(c, '请宋政良完成合成检查，不设截止时间。'))
    assert r['state'] == 'succeeded', r
    assert r['status'] == 'dispatched' and r['task_saved'] is True
    assert r['external_delivery'] == 'not_sent'
    assert r['workflow']['evidence_kind'] == 'live_model_transcript'
    assert r['workflow']['model_execution'] == 'live_deepseek_transcript'
    assert r.get('sha256') is None  # no audio evidence on a text command
    assert len(r['resources']) == 1
    res = r['resources'][0]
    assert res['resource_kind'] == 'task' and res['assignee']['name'] == '宋政良'
    assert res['no_due'] is True and res['due_at'] is None
    assert len(lab['calls']) == 1  # one LLM call, no ASR adapter involved
    assert len(ok(c.get('/api/v1/demo-mvp/tasks'))['items']) == 1
    # The draft input was produced by the live model, not local rules.
    input_view = ok(c.get(P + '/inputs/' + r['input_id']))
    assert input_view['provider'] == 'live_model'


def test_original_regression_sentence_dispatches_execution_tomorrow_afternoon(pilot, tmp_path):
    """The regression sentence must create an execution task due tomorrow at 17:00 Shanghai time."""
    text = '让宋政良明天下午完成项目报告'
    lab = setup_text(pilot, tmp_path, plan_factory=lambda t: text_plan(
        t, task_text='完成项目报告', assignee='宋政良', due_text='明天下午'))
    r = final_text(lab['c'], post_text(lab['c'], text))
    assert r['state'] == 'succeeded', r
    res = r['resources'][0]
    assert res['title'] == '完成项目报告' and res['category'] == 'execution'
    # The afternoon deadline convention resolves to 17:00 on the next Shanghai calendar day.
    expected = (datetime.now(CHINA) + timedelta(days=1)).replace(hour=17, minute=0, second=0, microsecond=0)
    due = datetime.fromisoformat(res['due_at'])
    assert due == expected, (res['due_at'], expected.isoformat())
    assert res['no_due'] is False


def test_explicit_chinese_date_path(pilot, tmp_path):
    """An explicit Chinese date must resolve to the intended Shanghai deadline."""
    tomorrow = (datetime.now(CHINA) + timedelta(days=1)).date()
    chinese = f'{tomorrow.year}年{tomorrow.month}月{tomorrow.day}日17:00前'
    text = f'请宋政良于{chinese}完成A1双向下派验收测试。'
    lab = setup_text(pilot, tmp_path, plan_factory=lambda t: text_plan(
        t, task_text='完成A1双向下派验收测试', assignee='宋政良', due_text=chinese))
    r = final_text(lab['c'], post_text(lab['c'], text))
    assert r['state'] == 'succeeded', r
    due = datetime.fromisoformat(r['resources'][0]['due_at'])
    assert due == datetime.combine(tomorrow, datetime.min.time(), CHINA).replace(hour=17, minute=0)


def test_explicit_no_due(pilot, tmp_path):
    """An explicit no-deadline action must dispatch with no_due and no timestamp."""
    lab = setup_text(pilot, tmp_path, plan_factory=lambda t: text_plan(t, no_due=True))
    r = final_text(lab['c'], post_text(lab['c'], '请宋政良完成合成检查，不设截止时间。'))
    assert r['state'] == 'succeeded', r
    assert r['resources'][0]['no_due'] is True and r['resources'][0]['due_at'] is None


def test_no_deadline_mentioned_auto_dispatches_no_due(pilot, tmp_path):
    """Omitting deadline text must dispatch as no_due without manual review."""
    lab = setup_text(pilot, tmp_path, plan_factory=lambda t: text_plan(t, due_text=None))
    r = final_text(lab['c'], post_text(lab['c'], '请宋政良完成合成检查。'))
    assert r['state'] == 'succeeded', r
    assert r['resources'][0]['no_due'] is True and r['resources'][0]['due_at'] is None


def test_entered_at_requires_tz_and_is_bounded(pilot, tmp_path):
    """Naive or stale entry timestamps must be rejected before model calls."""
    lab = setup_text(pilot, tmp_path)
    c = lab['c']
    assert c.post(L + '/text-commands', json={'text': '请宋政良完成合成检查。', 'entered_at': '2026-01-01T00:00:00', 'idempotency_key': uuid4().hex}).status_code == 422
    assert c.post(L + '/text-commands', json={'text': '请宋政良完成合成检查。', 'entered_at': '2000-01-01T00:00:00+08:00', 'idempotency_key': uuid4().hex}).status_code == 422
    assert lab['calls'] == []


def test_ambiguous_person_needs_review(pilot, tmp_path):
    """Duplicate person names must require selection without creating tasks."""
    lab = setup_text(pilot, tmp_path, plan_factory=lambda t: text_plan(t, assignee='王志明'))
    r = final_text(lab['c'], post_text(lab['c'], '请王志明完成合成检查，不设截止时间。'))
    assert r['state'] == 'needs_attention', r
    assert r['status'] == 'needs_review' and r['code'] == 'PERSON_SELECTION_REQUIRED'
    assert r['workflow']['code'] == 'PERSON_SELECTION_REQUIRED'
    assert r['reason']
    assert r['resources'] == []
    assert ok(lab['c'].get('/api/v1/demo-mvp/tasks'))['items'] == []


def test_ambiguous_date_needs_review(pilot, tmp_path):
    """Unresolved deadline text must require review without creating tasks."""
    lab = setup_text(pilot, tmp_path, plan_factory=lambda t: text_plan(t, due_text='夜间'))
    r = final_text(lab['c'], post_text(lab['c'], '请宋政良在夜间完成合成检查。'))
    assert r['state'] == 'needs_attention', r
    assert r['workflow']['code'] == 'DEADLINE_UNRESOLVED'
    assert ok(lab['c'].get('/api/v1/demo-mvp/tasks'))['items'] == []


def test_model_attention_requires_review(pilot, tmp_path):
    """Model-declared missing assignee fields must require attention."""
    lab = setup_text(pilot, tmp_path, plan_factory=lambda t: text_plan(t, assignee=None, needs_attention=True, missing_fields=['assignee']))
    r = final_text(lab['c'], post_text(lab['c'], '请完成合成检查，不设截止时间。'))
    assert r['state'] == 'needs_attention', r
    assert r['workflow']['code'] == 'MODEL_ATTENTION_REQUIRED'


def test_no_model_blocked_without_fallback(pilot, tmp_path):
    """A missing analyzer must block text dispatch without local fallback or task writes."""
    lab = setup_text(pilot, tmp_path, with_analyzer=False)
    r = final_text(lab['c'], post_text(lab['c'], '请宋政良完成合成检查，不设截止时间。'))
    assert r['state'] == 'blocked', r
    assert r['workflow']['code'] == 'MODEL_NOT_CONFIGURED'
    assert r['task_saved'] is False and r['resources'] == []
    assert lab['calls'] == [] and ok(lab['c'].get('/api/v1/demo-mvp/tasks'))['items'] == []


def test_duplicate_key_same_response_and_single_dispatch(pilot, tmp_path):
    """Repeating an identical request key must return one receipt/task with one model call."""
    lab = setup_text(pilot, tmp_path)
    c = lab['c']
    body = {'text': '请宋政良完成合成检查，不设截止时间。', 'entered_at': now_iso(), 'idempotency_key': uuid4().hex}
    first = ok(c.post(L + '/text-commands', json=body))
    second = ok(c.post(L + '/text-commands', json=body))
    assert first['id'] == second['id']
    assert first == second
    assert len(ok(c.get(L + '/text-commands'))['items']) == 1
    assert len(ok(c.get('/api/v1/demo-mvp/tasks'))['items']) == 1
    assert len(lab['calls']) == 1


def test_conflicting_idempotency_key_rejected(pilot, tmp_path):
    """Reusing a request key for changed text must produce an idempotency conflict."""
    lab = setup_text(pilot, tmp_path)
    c = lab['c']
    key = uuid4().hex
    ok(c.post(L + '/text-commands', json={'text': '请宋政良完成合成检查，不设截止时间。', 'entered_at': now_iso(), 'idempotency_key': key}))
    r = c.post(L + '/text-commands', json={'text': '请宋政良完成另一件合成检查，不设截止时间。', 'entered_at': now_iso(), 'idempotency_key': key})
    assert r.status_code == 409 and r.json()['error']['code'] == 'IDEMPOTENCY_CONFLICT'


def test_unknown_provider_no_retry_does_not_freeze_others(pilot, tmp_path):
    """A timeout must keep its reserve and unknown state while independent commands still run."""
    from app import live_model_budget as budget
    lab = setup_text(pilot, tmp_path, failure='timeout')
    c = lab['c']
    r = final_text(c, post_text(c, '请宋政良完成合成检查，不设截止时间。'))
    assert r['state'] == 'unknown', r
    assert r['workflow']['code'] == 'MODEL_PROVIDER_RESULT_UNKNOWN'
    s = budget.summary(lab['budget_file'], lab['cfg'])
    # An uncertain provider result keeps its reservation because usage cannot safely be assumed zero.
    assert s['held_or_settled_micro_cny'] == budget.RESERVE and s['stop_code'] is None
    # A distinct command runs independently; the first unknown is never retried.
    r2 = final_text(c, post_text(c, '请宋政良完成合成检查，不设截止时间。'))
    assert r2['id'] != r['id']
    assert r2['state'] == 'unknown'
    assert r2['workflow']['code'] == 'MODEL_PROVIDER_RESULT_UNKNOWN'
    assert final_text(c, r)['workflow'] == r['workflow']
    assert len(lab['calls']) == 2
    assert ok(c.get('/api/v1/demo-mvp/tasks'))['items'] == []


def test_restart_claim_without_result_becomes_unknown(pilot, tmp_path):
    """Recovery of a claimed command without a result must mark it unknown without retrying."""
    from app import demo_mvp as m
    from app.models import Session
    lab = setup_text(pilot, tmp_path)
    c = lab['c']
    with Session() as db:
        row = m._new(db, 'text_command', {
            'text': '请宋政良完成合成检查，不设截止时间。',
            'text_sha256': hashlib.sha256('请宋政良完成合成检查，不设截止时间。'.encode()).hexdigest(),
            'entered_at': now_iso(), 'source_type': 'keyboard_text',
            'created_by': {'id': 'pilot-owner', 'name': '合成领导'},
            'state': 'processing',
            'workflow': {'state': 'processing', 'phase': 'extracting',
                         'code': None, 'deadline_epoch': time.time() + 999,
                         'model_claim': {'at': m.now(), 'attempts': 1},
                         'live_stage_id': lab['cfg']['stage_id'],
                         'live_profile_sha256': lab['analyzer'].sha,
                         'authorization_generation': pilot.policy['generation'],
                         'authorization_configuration_sha256': pilot.policy['configuration_sha256']},
            'input_id': None, 'results': [], 'resources': [],
            'directory_context': None, 'external_delivery': 'not_sent',
            'notifications_sent': False,
        })
        db.commit()
        tc_id = row.id
    # A durable model claim is evidence of a possible send, so recovery must not call the provider again.
    asyncio.run(__import__('app.text_dispatch', fromlist=['recover_text']).recover_text(pilot.app))
    r = ok(c.get(L + '/text-commands/' + tc_id))
    assert r['state'] == 'unknown' and r['workflow']['code'] == 'MODEL_PROVIDER_RESULT_UNKNOWN'
    assert lab['calls'] == []


def test_cancel_processing_text_command(pilot, tmp_path):
    """Cancelling a queued processing command must persist the owner-cancelled state."""
    from app import demo_mvp as m
    from app.models import Session
    lab = setup_text(pilot, tmp_path)
    c = lab['c']
    with Session() as db:
        row = m._new(db, 'text_command', {
            'text': '请宋政良完成合成检查，不设截止时间。',
            'entered_at': now_iso(), 'source_type': 'keyboard_text',
            'created_by': {'id': 'pilot-owner', 'name': '合成领导'},
            'state': 'processing',
            'workflow': {'state': 'processing', 'phase': 'queued', 'code': None,
                         'deadline_epoch': time.time() + 999,
                         'queue_deadline_epoch': time.time() + 999},
            'input_id': None, 'results': [], 'resources': [],
            'directory_context': None, 'external_delivery': 'not_sent',
            'notifications_sent': False,
        })
        db.commit()
        tc_id = row.id
        version = row.version
    r = ok(c.post(L + '/text-commands/' + tc_id + '/cancel',
                  json={'idempotency_key': uuid4().hex, 'version': version}))
    assert r['state'] == 'cancelled' and r['operation'] == 'dispatch_cancelled'
    assert r['workflow']['code'] == 'OWNER_CANCELLED_DISPATCH'


def test_shared_voice_text_budget_old_key_compatibility(pilot, tmp_path):
    """Recording and text identities must coexist and settle correctly in the shared ledger."""
    from app import live_model_budget as budget
    lab = setup_text(pilot, tmp_path)
    file, cfg = lab['budget_file'], lab['cfg']
    # Old recording-style key still reserves/settles byte-identically.
    old = {'recording_id': str(uuid4()), 'audio_sha256': 'a' * 64, 'input_sha256': 'b' * 64}
    k = budget.reserve(file, cfg, old, b'wire')
    assert budget.settle(file, cfg, k, usage={'prompt_tokens': 1, 'completion_tokens': 1, 'total_tokens': 2})
    # Text identity is domain-separated and coexists in the same ledger.
    text = budget.text_command_identity(str(uuid4()), 'c' * 64)
    assert text['recording_id'].startswith('text-command:')
    assert text['audio_sha256'] != 'a' * 64
    k2 = budget.reserve(file, cfg, text, b'wire')
    assert budget.settle(file, cfg, k2, usage={'prompt_tokens': 1, 'completion_tokens': 1, 'total_tokens': 2})
    s = budget.summary(file, cfg)
    assert s['attempt_count'] == 2 and s['held_or_settled_micro_cny'] == 2 * (budget.INPUT_RATE + budget.OUTPUT_RATE)


def test_text_budget_concurrent_claim_atomic(pilot, tmp_path):
    """Two simultaneous claims of one command must yield one reserve and one no-retry rejection."""
    from app import live_model_budget as budget
    from app.voice_model import ModelError
    from concurrent.futures import ThreadPoolExecutor
    lab = setup_text(pilot, tmp_path)
    tc_id = str(uuid4())
    identity = budget.text_command_identity(tc_id, 'd' * 64)
    def claim(_):
        """Attempt one budget reservation and return either its key or the model error code."""
        try:
            return budget.reserve(lab['budget_file'], lab['cfg'], identity, b'wire')
        except ModelError as e:
            return str(e)
    # Both workers share the same durable identity; only one may acquire the paid-attempt claim.
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(claim, range(2)))
    assert sum(len(r) == 64 for r in results) == 1
    assert 'MODEL_ATTEMPT_ALREADY_CLAIMED_NO_RETRY' in results


def test_assignment_exact_no_analyzer_and_atomic_one_task(pilot):
    """An exact assignment must save one task idempotently without an analyzer."""
    lab = setup_directory(pilot)
    c = lab['c']
    people = lab['people']
    person = next(p for p in people['items'] if p['name'] == '宋政良')
    rev = {k: people[k] for k in ('roster_revision', 'authorization_revision')}
    due = (datetime.now(CHINA) + timedelta(days=2)).isoformat()
    key = uuid4().hex
    body = {'idempotency_key': key, 'title': '合成本人设备检查', 'assignee_id': person['id'],
            'due_at': due, 'no_due': False, 'category': 'execution', **rev}
    r1 = ok(c.post(L + '/assignments', json=body))
    assert r1['task_saved'] is True and r1['external_delivery'] == 'not_sent'
    assert r1['resources'][0]['resource_id'] == r1['resource_id']
    assert r1['resources'][0]['assignee']['id'] == person['id']
    r2 = ok(c.post(L + '/assignments', json=body))
    assert r2 == r1
    assert len(ok(c.get('/api/v1/demo-mvp/tasks'))['items']) == 1


def test_assignment_no_due(pilot):
    """An exact assignment with no_due must save a task without a deadline."""
    lab = setup_directory(pilot)
    c = lab['c']
    people = lab['people']
    person = next(p for p in people['items'] if p['name'] == '宋政良')
    rev = {k: people[k] for k in ('roster_revision', 'authorization_revision')}
    r = ok(c.post(L + '/assignments', json={
        'idempotency_key': uuid4().hex, 'title': '合成本人设备检查',
        'assignee_id': person['id'], 'no_due': True, 'category': 'execution', **rev}))
    assert r['resources'][0]['no_due'] is True and r['resources'][0]['due_at'] is None


def test_assignment_missing_conflicting_and_past_deadline(pilot):
    """Exact assignments must reject missing, contradictory or expired deadline fields."""
    lab = setup_directory(pilot)
    c = lab['c']
    people = lab['people']
    person = next(p for p in people['items'] if p['name'] == '宋政良')
    rev = {k: people[k] for k in ('roster_revision', 'authorization_revision')}
    base = {'assignee_id': person['id'], 'category': 'execution', **rev}
    assert c.post(L + '/assignments', json={**base, 'idempotency_key': uuid4().hex,
        'title': '缺少截止', 'no_due': False}).status_code == 422
    assert c.post(L + '/assignments', json={**base, 'idempotency_key': uuid4().hex,
        'title': '冲突', 'due_at': (datetime.now(CHINA) + timedelta(days=2)).isoformat(),
        'no_due': True}).status_code == 422
    assert c.post(L + '/assignments', json={**base, 'idempotency_key': uuid4().hex,
        'title': '过去', 'due_at': (datetime.now(CHINA) - timedelta(days=1)).isoformat(),
        'no_due': False}).status_code == 422


def test_assignment_out_of_scope_person_and_stale_revision(pilot):
    """Unknown assignees and stale roster revisions must block exact assignments."""
    lab = setup_directory(pilot)
    c = lab['c']
    people = lab['people']
    person = next(p for p in people['items'] if p['name'] == '宋政良')
    rev = {k: people[k] for k in ('roster_revision', 'authorization_revision')}
    base = {'title': '合成', 'category': 'execution', 'no_due': True}
    out = c.post(L + '/assignments', json={**base, 'idempotency_key': uuid4().hex,
        'assignee_id': 'dt-user-' + '0' * 64, **rev})
    assert out.status_code == 404
    stale = c.post(L + '/assignments', json={**base, 'idempotency_key': uuid4().hex,
        'assignee_id': person['id'], 'roster_revision': '0' * 64,
        'authorization_revision': rev['authorization_revision']})
    assert stale.status_code == 409 and stale.json()['error']['code'] == 'DIRECTORY_VERSION_CHANGED'
