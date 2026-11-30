"""Check delegate isolation, recording confirmation and role-routed notices.
Employee/pilot fixtures use only fake native identities, directory and transport.
Ownership and revocation must be rechecked at provider/send boundaries;
delegated audio requires manual confirmation rather than model dispatch."""
from uuid import uuid4

from test_employee_owner import employee, acknowledge, body
from test_personal_pilot import pilot
from test_leader_console import ok

P = '/api/v1/demo-mvp'
L = '/api/v1/leader'
E = '/api/v1/employee'


def test_delegate_isolation_assignment_receipt_and_revoke(employee, monkeypatch):
    """Isolate delegate work, route receipts and revoke access when the grant changes."""
    from app import demo_mvp as m
    from app.delegate_grant import actor_id
    from app.models import Record
    from app.service import unpack
    from sqlalchemy import select

    lab = employee['pilot']
    owner = employee['c']
    owner_task = employee['seed']()
    native = 'OTHER-SYNTHETIC-USER'
    lab.identity['user_id'] = native
    identifier = actor_id(lab.cfg['organization_id'], native)

    def sign_in(code):
        """Attempt fake native login and return the client and raw authentication response."""
        client, cfg = lab.bootstrap()
        response = client.post('/api/v1/auth/dingtalk', json={'code':code,'login_nonce':cfg['login_nonce']})
        return client,response

    import sys
    import delegate_admin
    def operator(action,version):
        """Run grant or revoke through the admin entrypoint against fixture configuration."""
        monkeypatch.setattr(delegate_admin,'configure',lambda args:lab.cfg)
        arguments=['delegate_admin.py',action,'--state-dir','unused','--private-config','unused',
                   '--organization-id','synthetic','--owner-scope-sha256','unused',
                   '--expected-version',str(version),'--review-ref','synthetic:isolated-test']
        if action=='grant':arguments+=['--employee-id',employee['other']]
        monkeypatch.setattr(sys,'argv',arguments)
        delegate_admin.main()

    before, response = sign_in('before-grant')
    assert response.status_code == 200
    before_session = ok(before.get('/api/v1/auth/session'))
    assert before_session['user']['role'] == 'member' and before_session['user']['access_scope'] == 'member'
    operator('grant',0)
    from test_owner_dual_push import grant as allow_notice
    allow_notice(employee)
    delegate, response = sign_in('after-grant')
    delegate.headers['X-CSRF-Token'] = ok(response)['csrf_token']
    session = ok(delegate.get('/api/v1/auth/session'))
    assert session['user']['id'] == identifier
    assert session['user']['can_switch_to_employee'] is True
    assert len(session['actor_binding_sha256']) == 64
    assert ok(owner.get('/api/v1/auth/session'))['user']['id'] == 'pilot-owner'
    assert ok(delegate.get(E+'/tasks'))['items'] == []
    snapshot = ok(delegate.get(L+'/workbench-snapshot'))
    assert snapshot['outgoing'] == [] and snapshot['tasks'] == [] and snapshot['requests'] == []
    assert delegate.get(L+'/push/receipts').status_code == 403
    assert delegate.get(L+'/departments').status_code == 403
    assert delegate.get(L+'/tasks/'+owner_task['id']).status_code == 404
    assert ok(delegate.get(L+'/history'))['items'] == []
    assert {item['id'] for item in ok(delegate.get(L+'/employees'))['items']} == {employee['own'],employee['other']}
    assert delegate.get(L+'/employees/'+employee['other']).status_code == 200
    assert len(ok(delegate.get(L+'/employees?q=其他'))['items']) == 1
    draft = ok(lab.draft(delegate,text='请合成本人完成合成检查。')[0])
    assert owner.get(P+'/inputs/'+draft['id']).status_code == 404
    action = {'action_id':draft['actions'][0]['action_id'],'category':'execution','title':'合成检查',
              'assignee_id':employee['other'],'no_due':True,'notify':False}
    path = P+'/inputs/'+draft['id']+'/confirm'
    request = {'version':draft['version'],'idempotency_key':uuid4().hex,'manual_text_usable':True,'actions':[action]}
    assert delegate.post(path,json=request).status_code == 422
    action['assignee_id'] = employee['own']
    conflicting=ok(lab.draft(delegate,text='请其他合成员工完成合成检查。')[0])
    conflicting_action={**action,'action_id':conflicting['actions'][0]['action_id']}
    rejected=delegate.post(P+'/inputs/'+conflicting['id']+'/confirm',
                           json={**request,'idempotency_key':uuid4().hex,
                                 'version':conflicting['version'],'actions':[conflicting_action]})
    assert rejected.status_code==422
    assert conflicting['actions'][0]['person_resolution']['selected_id']==employee['other']
    result = ok(delegate.post(path,json=request))
    task_id = result['results'][0]['task_id']
    assert ok(delegate.post(path,json=request)) == result
    assert owner.get(L+'/tasks/'+task_id).status_code == 404
    task = ok(owner.get(E+'/tasks/'+task_id))
    assert task['created_by']['id'] == identifier
    acknowledged = acknowledge(owner,task)
    assert ok(delegate.get(L+'/tasks/'+task_id))['id'] == task_id
    assert ok(delegate.get(L+'/messages'))['total'] == 1
    attachment_id=str(uuid4())
    attachment_url=f'{L}/tasks/{task_id}/attachments/{attachment_id}'
    ok(delegate.put(attachment_url,content=b'synthetic leader attachment',
                    headers={'X-A1-Filename':'synthetic.txt','Content-Type':'text/plain'}))
    assert owner.get(attachment_url).status_code==404
    assert delegate.get(f'{L}/tasks/{owner_task["id"]}/attachments/{attachment_id}').status_code==404
    message=ok(delegate.post(f'{L}/tasks/{task_id}/messages',json={'idempotency_key':str(uuid4()),
               'version':acknowledged['version'],'kind':'supplemental_instruction',
               'content':'请核对合成附件','attachment_ids':[attachment_id]}))
    assert message['in_app_state']=='persisted'
    assert owner.get(attachment_url.replace(L,E)).content==b'synthetic leader attachment'

    from app import owner_push
    from test_owner_dual_push import adapter
    import asyncio
    # Revoke between token acquisition and delivery to exercise the final authorization fence.
    sender, calls = adapter(employee,on_token=lambda:operator('revoke',1))
    with m.Session() as db:
        notices = [unpack(row) for row in db.scalars(select(Record).where(Record.kind=='mvp_notice'))]
        outbox = [item for item in notices if item.get('task_id')==task_id and item.get('owner_push_outbox')]
        outbox=[item for item in outbox if item['event_type']=='assignment']
        assert len(outbox)==1
        assert outbox[0]['recipient_stable_id']==employee['own'] and outbox[0]['roles']==['employee']
        box = next(row for row in db.scalars(select(Record).where(Record.kind=='mvp_notice'))
                   if unpack(row)==outbox[0])
        box_id, box_version = box.id, box.version
        cfg,_,policy,event = owner_push.eligible(db,box)
        assert owner_push.wire_payload(cfg,policy,event)['userid_list']==lab.cfg['owner_user_id']
    assert asyncio.run(owner_push.dispatch_one(box_id,box_version,sender=sender))['state']=='failed'
    assert len(calls)==1 and calls[0].url.path.endswith('/accessToken')
    assert delegate.get(L+'/tasks/'+task_id).status_code == 401
    after_revoke, response = sign_in('after-revoke')
    assert response.status_code == 200
    assert ok(after_revoke.get('/api/v1/auth/session'))['user']['role'] == 'member'
    latest=ok(owner.get(E+'/tasks/'+task_id))
    assert ok(owner.post(E+'/tasks/'+task_id+'/progress',json=body(latest,progress_percent=30)))['progress_percent']==30
    operator('grant',2)
    # A fresh grant cannot revive a session bound to the revoked grant generation.
    assert delegate.get(L+'/tasks/'+task_id).status_code == 401
    regranted, response = sign_in('after-regrant')
    assert response.status_code == 200
    assert ok(regranted.get('/api/v1/auth/session'))['user']['access_scope'] == 'delegated_owner_recipient'


def test_delegate_recording_runs_local_asr_without_model_and_rechecks_revoke(employee):
    """Use local ASR with manual confirmation and discard results after grant revocation."""
    from app import demo_mvp as m
    from app.delegate_grant import actor_id, lookup
    from app.models import Record
    from app.personal_policy import scope_hash
    from app.service import unpack
    from test_leader_console import recording, upload
    from test_recording_workflow_author import body as instruction_body

    lab = employee['pilot']
    owner = employee['c']
    calls = []
    text = '请合成本人完成合成设备检查，无截止时间。'
    native = 'OTHER-SYNTHETIC-USER'
    lab.identity['user_id'] = native
    identifier = actor_id(lab.cfg['organization_id'], native)
    revoke = False

    async def transcribe(value):
        """Return fake local ASR output, optionally revoking the delegate during transcription."""
        calls.append(value['recording_id'])
        if revoke:
            with m.Session() as db:
                row = lookup(db,lab.cfg)
                m._cas(db,row,row.version,{**unpack(row),'enabled':False})
                db.commit()
        return {'text':text,'audio_sha256':value['audio_sha256'],'completeness':'full','evidence_kind':'local_asr'}

    async def analyzer(_):
        """Fail if delegated audio reaches the model analyzer boundary."""
        raise AssertionError('delegated audio must not be forwarded to an analyzer')

    lab.app=m.build_app(instance_id=m.settings.instance_id,personal_code_resolver=lab.resolver,
                        recording_transcriber=transcribe,recording_analyzer=analyzer)
    with m.Session() as db:
        m._new(db,'personal_leader_grant',{'enabled':True,'actor_id':identifier,'name':'合成委托领导'},scope_hash(lab.cfg))
        db.commit()
    delegate,_ = lab.login()
    first = recording(delegate)
    ok(upload(delegate,first))
    detail = ok(delegate.get(L+'/recordings/'+first['id']))
    assert detail['workflow']['code']=='DELEGATE_MANUAL_CONFIRMATION_REQUIRED'
    assert detail['transcript']['text']==text and detail['dispatch']['state']=='not_dispatched'
    assert ok(delegate.get(L+'/tasks'))['items']==[]
    assert owner.get(L+'/recordings/'+first['id']).status_code==404
    assert owner.get(detail['audio_url']).status_code==404
    assert delegate.get(detail['audio_url']).status_code==200
    created = ok(delegate.post(L+'/recordings/'+first['id']+'/instruction',json=instruction_body(detail,text)))
    assert created['resources'][0]['assignee']['id']==employee['own']
    assert ok(owner.get(E+'/tasks/'+created['resources'][0]['resource_id']))['confirmation_method']=='human'
    revoke = True
    second = recording(delegate)
    ok(upload(delegate,second))
    assert delegate.get(L+'/recordings/'+second['id']).status_code==401
    with m.Session() as db:
        saved=unpack(db.get(Record,second['id']))
        assert 'asr_result' not in saved['workflow'] and saved['input_id'] is None
    assert calls==[first['id'],second['id']]


def test_two_way_owner_scope_peer_employee_and_role_routed_notices(employee):
    """Keep owner/peer views isolated and route lifecycle notices by recipient role."""
    from app import demo_mvp as m, owner_push
    from app.delegate_grant import actor_id, lookup
    from app.models import Record
    from app.personal_policy import scope_hash
    from app.service import unpack
    from sqlalchemy import select
    from test_owner_dual_push import grant as notice_policy
    import asyncio
    import json
    import httpx

    lab=employee['pilot']
    owner=employee['c']
    prior=employee['seed'](employee['other'])
    private_owner_task=employee['seed']()
    peer_native='OTHER-SYNTHETIC-USER'
    peer_actor=actor_id(lab.cfg['organization_id'],peer_native)
    with m.Session() as db:
        m._new(db,'personal_leader_grant',{'enabled':True,'actor_id':peer_actor,'name':'其他合成员工'},scope_hash(lab.cfg))
        db.commit()
    lab.identity['user_id']=peer_native
    peer,_=lab.login()
    assert 'assignment' not in ok(owner.get(L+'/config'))['scope']
    assert {item['id'] for item in ok(owner.get(L+'/employees'))['items']}=={employee['own'],employee['other']}
    assert owner.get(L+'/departments').status_code==200
    assert owner.get(L+'/employees/'+employee['own']).status_code==200
    assert ok(peer.get(E+'/session'))['user']['id']==employee['other']
    assert ok(peer.get(E+'/push/status'))['audience']=='verified_pair_self'
    assert ok(peer.get(E+'/profile'))['display_name']=='其他合成员工'
    assert peer.get(E+'/tasks/'+prior['id']).status_code==200
    assert peer.get(E+'/tasks/'+private_owner_task['id']).status_code==404
    assert owner.get(L+'/tasks/'+prior['id']).status_code==200
    notice_policy(employee,allowed_events=['assignment','acknowledged','submitted','accepted'],accepted_receiver_delivery=True)

    draft=ok(lab.draft(owner,text='请其他合成员工完成双向合成检查。')[0])
    action={'action_id':draft['actions'][0]['action_id'],'category':'execution','title':'双向合成检查',
            'assignee_id':employee['own'],'no_due':True,'notify':False}
    request={'version':draft['version'],'idempotency_key':uuid4().hex,'manual_text_usable':True,'actions':[action]}
    url=P+'/inputs/'+draft['id']+'/confirm'
    assert owner.post(url,json=request).status_code==422
    action['assignee_id']=employee['other']
    task_id=ok(owner.post(url,json=request))['results'][0]['task_id']
    assert owner.get(E+'/tasks/'+task_id).status_code==404
    assert peer.get(L+'/tasks/'+task_id).status_code==404
    task=acknowledge(peer,ok(peer.get(E+'/tasks/'+task_id)))
    attach_id=str(uuid4())
    url=f'{E}/tasks/{task_id}/attachments/{attach_id}'
    ok(peer.put(url,content=b'synthetic peer evidence',
                headers={'X-A1-Filename':'peer.txt','Content-Type':'text/plain'}))
    task=ok(peer.post(E+'/tasks/'+task_id+'/progress',json=body(task,submit_for_acceptance=True,
            artifact='合成成果',attachment_ids=[attach_id])))
    assert task['status']=='awaiting_acceptance'
    assert owner.get(url.replace(E,L)).content==b'synthetic peer evidence'
    assert peer.get(url.replace(E,L)).status_code==404
    reviewed=ok(owner.post(P+'/tasks/'+task_id+'/review',json={
        'version':task['version'],'idempotency_key':uuid4().hex,'decision':'accept','reason':'合成验收'}))
    assert reviewed['status']=='completed'
    assert ok(peer.get(E+'/tasks/'+task_id))['status']=='completed'
    assert ok(peer.get(E+'/revision'))['revision']!=ok(owner.get(E+'/revision'))['revision']
    assert task_id in {item['task_id'] for item in ok(peer.get(E+'/messages'))['items']}
    assert private_owner_task['id'] not in {item['task_id'] for item in ok(peer.get(E+'/messages'))['items']}

    with m.Session() as db:
        boxes=[row for row in db.scalars(select(Record).where(Record.kind=='mvp_notice'))
               if (value:=unpack(row)).get('task_id')==task_id and value.get('owner_push_outbox')]
        expected={'assignment':peer_native,'acknowledged':lab.cfg['owner_user_id'],
                  'submitted':lab.cfg['owner_user_id'],'accepted':peer_native}
        assert len(boxes)==len(expected)
        for box in boxes:
            cfg,_,policy,event=owner_push.eligible(db,box)
            payload=owner_push.wire_payload(cfg,policy,event)
            assert payload['userid_list']==expected[event['type']] and payload['to_all_user'] is False
            card=payload['msg']['action_card']
            assert card['title']=='A1：'+owner_push.BRIEF[event['type']]
            if event['type']=='accepted':
                assert card['markdown'].startswith('## 任务已验收完成\n\n')
                assert card['markdown'].split('\n\n[遇到问题？点此反馈](', 1)[0].endswith('已确认「双向合成检查」完成，任务已正式结束。可在 A1 中归档。')
            else:
                assert card['markdown'].split('\n\n[遇到问题？点此反馈](', 1)[0].endswith('任务：双向合成检查')
            assert '合成成果' not in card['markdown']
        assignment=next(row for row in boxes if unpack(row)['event_type']=='assignment')
        assignment_id,assignment_version=assignment.id,assignment.version
    sends=[]
    def transport(request):
        """Simulate token, send and receipt endpoints while checking the intended peer recipient."""
        if request.url.path.endswith('/accessToken'):
            return httpx.Response(200,json={'accessToken':'SYNTHETIC-ONLY'})
        if request.url.path.endswith('/getsendresult'):
            assert json.loads(request.content)['task_id']==811
            return httpx.Response(200,json={'errcode':0,'send_result':{'read_user_id_list':[peer_native]}})
        payload=json.loads(request.content)
        sends.append(payload)
        assert payload['userid_list']==peer_native and payload['to_all_user'] is False
        assert payload['msg']['action_card']['markdown'].split('\n\n[遇到问题？点此反馈](', 1)[0].endswith('任务：双向合成检查')
        return httpx.Response(200,json={'errcode':0,'task_id':811})
    sender=owner_push.DingTalkNotice(transport=httpx.MockTransport(transport))
    sent=asyncio.run(owner_push.dispatch_one(assignment_id,assignment_version,sender=sender))
    assert sent['state']=='accepted' and len(sends)==1
    with m.Session() as db:
        sent_version=db.get(Record,assignment_id).version
    receipt=asyncio.run(owner_push.query_one(assignment_id,sent_version,sender=sender))
    assert receipt['delivery_state']=='platform_reported_read'
    assert assignment_id in {item['id'] for item in ok(peer.get(E+'/push/receipts'))['items']}
    assert assignment_id not in {item['id'] for item in ok(owner.get(E+'/push/receipts'))['items']}
    with m.Session() as db:
        grant=lookup(db,lab.cfg)
        m._cas(db,grant,grant.version,{**unpack(grant),'enabled':False})
        db.commit()
    assert peer.get(E+'/session').status_code==401
    assert {item['id'] for item in ok(owner.get(L+'/employees'))['items']}=={employee['own'],employee['other']}
    assert owner.get(L+'/tasks/'+task_id).status_code==200
