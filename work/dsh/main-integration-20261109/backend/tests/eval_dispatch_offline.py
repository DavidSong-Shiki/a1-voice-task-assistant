"""Explicit-path synthetic voice evaluation; never collected by the normal suite.
The pilot fixture drives recording workflows with corpus ASR and model transports.
See the T3 REPORT for live/replay commands; expectations never reach the model.
Live mode is explicit, endpoint-restricted, and permits one paid call per case.
"""
import asyncio
import hashlib
import json
import os
import stat
from urllib.parse import urlsplit
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from test_personal_pilot import pilot
from test_leader_console import recording, upload, ok
from test_employee_lifecycle_events import outboxes
from test_person_context_seam import ApprovedDirectory

DEFAULT_CASES = Path('/Users/shiki/Projects/OtherProjects/A1 语音任务助手/outputs/acceptance/colloquial-coverage-20261105')
# Corpus dates are in 2026: Shanghai is UTC+08, including on Windows without tzdata.
SHANGHAI = timezone(timedelta(hours=8), 'Asia/Shanghai')
NO_DEADLINE = {'none', 'unspecified', 'vague_no_invent', 'missing_context'}


def text_sha(text):
    """Return the UTF-8 text digest binding archived responses to their exact input."""
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def reject_links(path, *, fd=None):
    """Reject linked output paths or descriptors that are not singly linked regular files."""
    if fd is not None:
        info = os.fstat(fd)
        # Validate the opened inode as well as the path to catch linked output targets.
        if info.st_nlink != 1 or not stat.S_ISREG(info.st_mode):
            raise ValueError('OUTPUT_LINK_REJECTED')
        return
    for part in (Path(path), *Path(path).parents):
        if part.is_symlink() or (part.exists() and
                getattr(part.lstat(), 'st_file_attributes', 0) & 0x400):
            raise ValueError('EVAL_LINK_NOT_ALLOWED')


def append_row(path, row):
    """Append one JSON journal row using guarded creation and file descriptor validation."""
    path = Path(path)
    reject_links(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and not stat.S_ISREG(path.stat().st_mode):
        raise ValueError('EVAL_OUTPUT_NOT_REGULAR')
    # Exclusive creation for new files; no-follow for already validated journals.
    flags = os.O_WRONLY | os.O_APPEND | getattr(os, 'O_NOFOLLOW', 0)
    flags |= 0 if path.exists() else os.O_CREAT | os.O_EXCL
    fd = os.open(path, flags, 0o600)
    try:
        reject_links(path, fd=fd)
    except BaseException:
        os.close(fd)
        raise
    with os.fdopen(fd, 'a', encoding='utf-8') as stream:
        stream.write(json.dumps(row, ensure_ascii=False) + '\n')
        stream.flush()


def validate_endpoint(endpoint):
    """Allow only the exact HTTPS model endpoint without credentials, query, or fragment."""
    url = urlsplit(endpoint)
    if (url.scheme != 'https' or url.netloc != 'api.deepseek.com'
            or url.username is not None or url.password is not None
            or url.path != '/chat/completions' or url.query or url.fragment):
        raise ValueError('EVAL_HOST_NOT_ALLOWED')


# The pilot fixture disables the base native transport. Only this guarded,
# explicitly selected live transport retains its implementation; no global undo.
class _EvalNativeTransport(httpx.AsyncHTTPTransport):
    """Retain the native request implementation for the explicitly guarded live evaluation path."""
    handle_async_request = httpx.AsyncHTTPTransport.handle_async_request


class LiveRecordingTransport(httpx.AsyncBaseTransport):
    """Guard one paid request per case and archive validated, secret-free responses."""
    def __init__(self, path, case_id, input_kind, *, inner=None, record_attempt=False,
                 endpoint="https://api.deepseek.com/chat/completions"):
        """Validate the endpoint and bind the journal, case identity, and inner transport."""
        validate_endpoint(endpoint)
        self.path = Path(path)
        self.case_id = case_id
        self.input_kind = input_kind
        self.inner = inner if inner is not None else _EvalNativeTransport(retries=0)
        self.record_attempt = record_attempt
        self.calls = 0
        self.error = None

    async def handle_async_request(self, request):
        """Validate and journal one model attempt, rejecting retries and unsafe provider responses."""
        failure = None
        retry = False
        try:
            if (request.url.scheme != 'https' or request.url.host != 'api.deepseek.com'
                    or request.url.port is not None or request.url.username or request.url.password
                    or request.url.path != '/chat/completions' or request.method != 'POST'):
                failure = 'EVAL_HOST_NOT_ALLOWED'
                raise ValueError()
            if self.calls:
                # Product retries may run; they must never create a second paid call.
                failure = self.error or 'EVAL_ONE_MODEL_CALL_PER_CASE'
                retry = True
                raise ValueError()
            self.calls += 1
            text = json.loads(json.loads(request.content)['messages'][-1]['content'])['text']
            identity = {'case_id': self.case_id, 'input_kind': self.input_kind,
                        'input_sha256': text_sha(text)}
            if self.record_attempt:
                append_row(self.path, {**identity, 'state': 'attempt_started'})
            response = await self.inner.handle_async_request(request)
            try:
                if 300 <= response.status_code < 400:
                    failure = 'EVAL_REDIRECT_NOT_ALLOWED'
                    raise ValueError()
                # Bound archived responses and reject echoed credentials before writing any body.
                raw = b''
                async for chunk in response.aiter_bytes():
                    raw += chunk
                    if len(raw) > 262144:
                        failure = 'EVAL_RESPONSE_TOO_LARGE'
                        raise ValueError()
                authorization = request.headers.get('Authorization', '')
                secrets = [authorization]
                if authorization.lower().startswith('bearer '):
                    secrets.append(authorization[7:])
                decoded = raw.decode('utf-8', errors='replace')
                if any(secret and (secret.encode('utf-8') in raw or secret in decoded)
                       for secret in secrets):
                    failure = 'PROVIDER_RESPONSE_ECHOED_SECRET'
                    raise ValueError()
                data = json.loads(raw)
            finally:
                await response.aclose()
            saved = {'case_id': self.case_id, 'input_kind': self.input_kind,
                     'input_sha256': text_sha(text), 'status_code': response.status_code,
                     'response_json': data}
            append_row(self.path, saved)
            return httpx.Response(response.status_code, json=data)
        except Exception as error:
            failure = failure or 'TRANSPORT_ERROR:' + type(error).__name__
        # Raise outside the handler so even __context__ contains no provider error.
        self.error = failure
        if retry:
            raise httpx.RequestError(failure) from None
        raise ValueError(failure) from None

    async def aclose(self):
        """Close the inner transport and expose only a sanitized failure code on error."""
        failure = None
        try:
            await self.inner.aclose()
        except Exception as error:
            failure = 'TRANSPORT_ERROR:' + type(error).__name__
        if failure:
            self.error = self.error or failure
            raise ValueError(failure) from None


def load_responses(path, input_kind):
    """Index validated response rows by input digest, rejecting conflicting saved results."""
    index = {}
    with Path(path).open(encoding='utf-8') as stream:
        for line in stream:
            if not line.strip():
                continue
            row = json.loads(line)
            if set(row) == {'case_id', 'input_kind', 'input_sha256', 'state'} and row['state'] == 'attempt_started':
                continue
            if set(row) != {'case_id', 'input_kind', 'input_sha256', 'status_code', 'response_json'}:
                raise ValueError('Invalid saved-response fields')
            if row['input_kind'] != input_kind:
                continue
            digest = row['input_sha256']
            if digest in index and any(index[digest][key] != row[key] for key in ('status_code', 'response_json')):
                raise ValueError('Conflicting saved responses for the same input')
            index[digest] = row
    return index


def replay_transport(index, text):
    """Return a mock transport for the exact saved input, or None when no response exists."""
    saved = index.get(text_sha(text))
    if saved is None:
        return None

    def provider(request):
        """Replay the archived response only when submitted text matches the expected digest."""
        actual = json.loads(json.loads(request.content)['messages'][-1]['content'])['text']
        if text_sha(actual) != text_sha(text):
            raise ValueError('EVAL_REPLAY_INPUT_MISMATCH')
        return httpx.Response(saved['status_code'], json=saved['response_json'])

    return httpx.MockTransport(provider)


def load_options():
    """Validate corpus, mode, protected paths, and resume journals before creating output."""
    mode = os.environ.get('A1_EVAL_MODE', 'replay')
    kind = os.environ.get('A1_EVAL_INPUT', 'text')
    if mode not in ('live', 'replay') or kind not in ('text', 'asr'):
        raise ValueError('Invalid A1_EVAL_MODE or A1_EVAL_INPUT')
    out = Path(os.environ['A1_EVAL_OUT']).absolute()
    responses = Path(os.environ['A1_EVAL_RESPONSES']).absolute()
    reject_links(out)
    reject_links(responses)
    out = out.resolve()
    responses = responses.resolve()
    resume = os.environ.get('A1_EVAL_RESUME') == '1'
    directory = Path(os.environ.get('A1_EVAL_CASES_DIR', DEFAULT_CASES))
    cases = json.loads((directory / 'cases.json').read_text(encoding='utf-8'))
    people = json.loads((directory / 'directory.json').read_text(encoding='utf-8'))
    limit = int(os.environ.get('A1_EVAL_LIMIT', '120'))
    if limit < 1 or not cases or len({case['id'] for case in cases}) != len(cases):
        raise ValueError('Invalid limit or cases')
    cases = cases[:limit]
    asr = {}
    if kind == 'asr':
        asr = {row['id']: row['text'] for row in map(json.loads, (directory / 'asr/results.jsonl').read_text(encoding='utf-8').splitlines())}
    for case in cases:
        case['input_text'] = case['text'] if kind == 'text' else asr[case['id']]
    reserved = {'results.jsonl', 'results-partial.jsonl', 'summary.json'}
    if responses in {out / name for name in reserved} or (out / 'pytest-tmp') in (responses, *responses.parents):
        raise ValueError('Response archive must differ from result files')
    configured_key = os.environ.get('A1_EVAL_KEY_FILE')
    key_path = Path(configured_key).resolve() if configured_key else None
    if mode == 'live' and key_path is None:
        raise ValueError('EVAL_KEY_FILE_REQUIRED')
    key_file = str(key_path) if mode == 'live' else None
    for protected in [directory.resolve(), *([key_path.parent] if key_path else [])]:
        if out == protected or out in protected.parents or protected in out.parents:
            raise ValueError('EVAL_OUTPUT_OVERLAPS_INPUT')
    if mode == 'live' and out not in responses.parents:
        raise ValueError('EVAL_ARCHIVE_OUTSIDE_OUTPUT')
    if out.exists():
        if not out.is_dir():
            raise ValueError('EVAL_OUTPUT_NOT_DIRECTORY')
        for entry in out.rglob('*'):
            # pytest owns basetemp and creates *current links inside it. They are
            # not evaluation output targets; only accept links confined there.
            pytest_tmp = out / 'pytest-tmp'
            if pytest_tmp in entry.parents:
                if entry.is_symlink() and entry.resolve().is_relative_to(pytest_tmp):
                    continue
            reject_links(entry)
            if not entry.is_dir() and not entry.is_file():
                raise ValueError('EVAL_OUTPUT_NOT_REGULAR')
            if (out / 'pytest-tmp') in (entry, *entry.parents):
                continue
            if entry.is_file() and os.stat(entry).st_nlink != 1:
                raise ValueError('OUTPUT_LINK_REJECTED')
            if not resume:
                raise ValueError('EVAL_OUTPUT_NOT_EMPTY')
            if entry not in {out / name for name in reserved} | {responses} and entry not in responses.parents:
                raise ValueError('EVAL_UNKNOWN_OUTPUT_ARTIFACT')
    index = load_responses(responses, kind) if mode == 'replay' else {}
    completed, attempted = {}, set()
    if mode == 'live' and resume and responses.exists():
        # Validate every row before allowing any further call or output write.
        load_responses(responses, kind)
        for line in responses.read_text(encoding='utf-8').splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            if row['input_kind'] != kind:
                continue
            identity = (row['case_id'], row['input_sha256'])
            if 'response_json' in row:
                completed[identity] = row
            else:
                attempted.add(identity)
    out.mkdir(parents=True, exist_ok=True)
    return {'mode': mode, 'input_kind': kind, 'out': out, 'responses': responses,
            'people': people, 'cases': cases, 'key_file': key_file, 'resume': resume,
            'index': index, 'completed': completed, 'attempted': attempted}


def setup_eval(pilot, tmp_path, people, anchor, text, transport, key_file=None):
    """Build an isolated recording app with a corpus directory, ASR stub, and explicit model transport."""
    from app import demo_mvp as m, live_model_budget as budget
    from app.enterprise_directory import authorize_all, sync, stable_id
    from app.personal_policy import scope_hash
    from app.live_model import STAGE, LiveAnalyzer
    from app.live_enable_checkpoint import create

    # No model-settings directory (including one inherited from the shell) is read.
    # Only the temporary pilot configuration and explicit key-file path are used.
    departments = list(dict.fromkeys(person['department'] for person in people))

    class EvalDirectory(ApprovedDirectory):
        """Expose corpus people through a fake directory with the evidence required for evaluation."""
        evidence_kind = 'dingtalk_readonly'

        async def children(self, parent):
            """Return corpus department nodes beneath the root directory."""
            return [{'dept_id': i + 2, 'parent_id': 1, 'name': name}
                    for i, name in enumerate(departments)] if str(parent) == '1' else []

        async def members(self, department, cursor):
            """Return corpus people belonging to the requested department in one complete page."""
            i = int(department) - 2
            return {'list': [{'userid': person['id'], 'name': person['name']}
                             for person in people if 0 <= i < len(departments)
                             and person['department'] == departments[i]], 'has_more': False}

    authorize_all(authorization_ref='synthetic:eval-directory', synthetic=False)
    asyncio.run(sync(EvalDirectory(pilot.cfg['organization_id'])))
    folder = tmp_path / 'eval-private'
    folder.mkdir(mode=0o700)
    if key_file is None:
        key = folder / 'fake-key.raw'
        key.write_text('SYNTHETIC-KEY-NOT-A-CREDENTIAL', encoding='utf-8')
        key.chmod(0o600)
        key_file = str(key)
    ledger = tmp_path / 'eval-budget'
    ledger.mkdir(mode=0o700)
    (ledger / 'data').mkdir(mode=0o700)
    now = datetime.now(timezone.utc)
    floor = min(datetime.fromisoformat(anchor), now) - timedelta(seconds=5)
    cfg = {'version': 2, 'enabled': True, 'mode': 'live_deepseek_transcript',
           'stage_id': STAGE, 'authorization_ref': 'synthetic:eval-grant',
           'account_ref': 'SYNTHETIC-EVAL', 'owner_scope_sha256': scope_hash(pilot.cfg),
           'authorized_after': floor.isoformat(),
           'pricing_verified_at': (now - timedelta(seconds=10)).isoformat(),
           'pricing_valid_until': (now + timedelta(hours=1)).isoformat(),
           'pricing_ref': 'synthetic:eval-only', 'asr_socket': '/run/asr/service.sock',
           'api_key_file': key_file, 'budget_state_dir': str(ledger)}
    profile = folder / 'live.json'
    profile.write_text(json.dumps(cfg), encoding='utf-8')
    profile.chmod(0o600)
    budget.initialize(budget.path(ledger), cfg)
    create(cfg, enabled_after=floor.isoformat(), enable_ref='synthetic:eval-enable')

    async def asr(request):
        """Return supplied corpus text bound to the uploaded audio digest."""
        return {'text': text, 'audio_sha256': request['audio_sha256'],
                'evidence_kind': 'local_asr', 'completeness': 'full',
                'provider': {'name': 'SYNTHETIC-EVAL-TEXT'}}

    asr.evidence_kind = 'local_asr'
    analyzer = LiveAnalyzer(profile, pilot.state, transport=transport)
    pilot.app = m.build_app(instance_id=m.settings.instance_id,
                           personal_code_resolver=pilot.resolver,
                           recording_transcriber=asr, recording_analyzer=analyzer)
    return {'c': pilot.login()[0], 'recipient_map': {
        stable_id('user', pilot.cfg['organization_id'], person['id']): person['id']
        for person in people}}


def score(case, item, tasks, recipient_map, outbox_count, *, missing=False):
    """Compare workflow, recipients, deadlines, and outbox effects against corpus expectations."""
    expected = case['expected']
    flow = item.get('workflow', {})
    code = 'MISSING_SAVED_RESPONSE' if missing else flow.get('code')
    if missing:
        actual = 'blocked'
    elif flow.get('state') == 'succeeded' and tasks:
        actual = 'auto' if len(tasks) == 1 else 'auto_multi'
    elif flow.get('person_selection') or code == 'PERSON_SELECTION_REQUIRED':
        actual = 'choose_employee'
    elif flow.get('state') in ('failed', 'unknown', 'blocked', 'cancelled') or flow.get('state') == 'succeeded':
        actual = 'blocked'
    else:
        actual = 'review'
    recipients = sorted({recipient_map.get(task['assignee']['id'], 'UNMAPPED:' + task['assignee']['id']) for task in tasks})
    # Stable application identifiers must resolve to corpus identities before recipient comparison.
    wanted = expected.get('recipient_ids')
    wanted = sorted(wanted if isinstance(wanted, list) else [wanted] if wanted else [])
    wrong_person = bool(tasks) and recipients != wanted
    outcome = expected['outcome']
    misdispatch = bool(tasks) and (outcome in ('review', 'no_dispatch', 'review_existing_task') or wrong_person)
    passed = (actual == outcome and (outcome == 'choose_employee' or not wrong_person)) if outcome in ('auto', 'auto_multi', 'choose_employee') else not tasks
    rule = expected['deadline_rule']
    invented = rule in NO_DEADLINE and any(task.get('due_at') for task in tasks)
    deadline_ok = not invented
    for task in tasks:
        due = task.get('due_at')
        if rule in NO_DEADLINE:
            continue
        if not due:
            deadline_ok = False
            continue
        parsed = datetime.fromisoformat(due)
        # Relative deadlines follow the recording's Shanghai day, not the host's local timezone.
        anchor = datetime.fromisoformat(item['created_at']).astimezone(SHANGHAI)
        if rule in ('today', 'tomorrow', 'tomorrow_afternoon_policy', 'end_of_day_policy'):
            days = 1 if rule in ('tomorrow', 'tomorrow_afternoon_policy') else 0
            deadline_ok &= parsed.astimezone(SHANGHAI).date() == (anchor + timedelta(days=days)).date()
        else:
            deadline_ok &= parsed == datetime.fromisoformat(rule)
    return {'id': case['id'], 'scenario': case['scenario'], 'expected': expected,
            'actual': actual, 'error_code': code, 'passed': bool(passed and deadline_ok and not outbox_count and not missing),
            'misdispatch': misdispatch, 'invented_deadline': invented,
            'deadline_ok': bool(deadline_ok), 'task_count': len(tasks),
            'recipient_ids': recipients, 'due_at': [task.get('due_at') for task in tasks],
            'recording_created_at': item.get('created_at'), 'outbox_count': outbox_count}


def evaluate_case(pilot, tmp_path, monkeypatch, case, options):
    """Run or replay one corpus case at its fixed clock and return the scored result."""
    from app import recording_workflow

    class EvaluationTime(datetime):
        """Freeze workflow time at the current corpus case anchor."""
        @classmethod
        def now(cls, tz=None):
            """Return the case anchor in the requested timezone, or as a naive datetime."""
            fixed = datetime.fromisoformat(case['context']['now'])
            return fixed.astimezone(tz) if tz else fixed.replace(tzinfo=None)

    # Preserve the product's past-deadline check, evaluated at the corpus clock.
    monkeypatch.setattr(recording_workflow, 'datetime', EvaluationTime)
    monkeypatch.delenv('A1_MODEL_SETTINGS_DIR', raising=False)
    text = case['input_text']
    identity = (case['id'], text_sha(text))
    saved = options.get('completed', {}).get(identity)
    if saved is not None:
        transport = replay_transport({text_sha(text): saved}, text)
    # An attempt without a saved response has unknown cost/result; never call it again.
    elif identity in options.get('attempted', set()):
        row = score(case, {}, [], {}, len(outboxes()), missing=True)
        row['error_code'] = 'PREVIOUS_ATTEMPT_UNKNOWN'
        return row
    elif options['mode'] == 'replay':
        transport = replay_transport(options['index'], text)
        if transport is None:
            return score(case, {}, [], {}, len(outboxes()), missing=True)
    else:
        transport = LiveRecordingTransport(options['responses'], case['id'], options['input_kind'], record_attempt=True)
    lab = setup_eval(pilot, tmp_path, options['people'], case['context']['now'], text,
                     transport, options['key_file'])
    from app.models import Session, Record
    c = lab['c']
    item = recording(c)
    with Session() as db:
        db.get(Record, item['id']).created_at = case['context']['now']
        db.commit()
    ok(upload(c, item))
    item = ok(c.get('/api/v1/leader/recordings/' + item['id']))
    task_list = ok(c.get('/api/v1/demo-mvp/tasks'))['items']
    tasks = [ok(c.get('/api/v1/leader/tasks/' + task['id'])) for task in task_list]
    row = score(case, item, tasks, lab['recipient_map'], len(outboxes()))
    if isinstance(transport, LiveRecordingTransport) and transport.error:
        row.update(error_code=transport.error, passed=False)
    return row


def summarize(results):
    """Aggregate passes, dispatch errors, and scenario counts across completed cases."""
    def groups(key):
        """Count total and passing results grouped by the supplied key function."""
        values = {}
        for row in results:
            name = key(row)
            bucket = values.setdefault(name, {'total': 0, 'passed': 0})
            bucket['total'] += 1
            bucket['passed'] += int(row['passed'])
        return values

    auto = [row for row in results if row['expected']['outcome'] in ('auto', 'auto_multi')]
    success = sum(row['passed'] for row in auto)
    return {'total': len(results), 'passed': sum(row['passed'] for row in results),
            'by_expected': groups(lambda row: row['expected']['outcome']),
            'auto_direct_success_count': success, 'auto_total': len(auto),
            'auto_direct_success_rate': success / len(auto) if auto else None,
            'misdispatch_count': sum(row['misdispatch'] for row in results),
            'invented_deadline_count': sum(row['invented_deadline'] for row in results),
            'missing_count': sum(row['error_code'] == 'MISSING_SAVED_RESPONSE' for row in results),
            'by_scenario': groups(lambda row: row['scenario'])}


def pytest_generate_tests(metafunc):
    """Parametrize explicitly selected evaluation tests from the validated corpus options."""
    if 'eval_case' in metafunc.fixturenames:
        options = load_options()
        metafunc.config._a1_eval_options = options
        metafunc.parametrize('eval_case', options['cases'], ids=[case['id'] for case in options['cases']])


@pytest.fixture(scope='session')
def eval_results(request):
    """Collect scores and write guarded final results and summary artifacts on teardown."""
    options = request.config._a1_eval_options
    results = []
    if options['resume']:
        for name in ('results.jsonl', 'summary.json'):
            path = options['out'] / name
            reject_links(path)
            path.unlink(missing_ok=True)
    options['out'].mkdir(parents=True, exist_ok=True)
    if options['mode'] == 'live':
        # Completed and uncertain attempts are both excluded from additional paid calls.
        pending = sum((case['id'], text_sha(case['input_text'])) not in
                      options['completed'].keys() | options['attempted']
                      for case in options['cases'])
        message = f"将调用模型 {pending} 次"
        reporter = request.config.pluginmanager.get_plugin('terminalreporter')
        if reporter is not None:
            reporter.write_line(message)
        else:
            print(message, flush=True)
    try:
        yield options, results
    finally:
        ordered = sorted(results, key=lambda row: row['id'])
        reject_links(options['out'] / 'results.jsonl')
        with (options['out'] / 'results.jsonl').open('x', encoding='utf-8') as stream:
            reject_links(options['out'] / 'results.jsonl', fd=stream.fileno())
            stream.write(''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in ordered))
        summary = {**summarize(ordered), 'mode': options['mode'], 'input_kind': options['input_kind'],
                   'requested_total': len(options['cases']), 'evidence_kind': 'synthetic_offline_eval'}
        reject_links(options['out'] / 'summary.json')
        with (options['out'] / 'summary.json').open('x', encoding='utf-8') as stream:
            reject_links(options['out'] / 'summary.json', fd=stream.fileno())
            stream.write(json.dumps(summary, ensure_ascii=False, indent=2) + '\n')


def test_eval_dispatch(eval_case, pilot, tmp_path, monkeypatch, eval_results):
    """Evaluate one corpus case and journal its score for the final session summary."""
    options, results = eval_results
    row = evaluate_case(pilot, tmp_path, monkeypatch, eval_case, options)
    append_row(options['out'] / 'results-partial.jsonl', row)
    results.append(row)
