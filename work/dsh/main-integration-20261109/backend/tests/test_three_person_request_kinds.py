"""Test report, confirmation and query semantics on the paired personal APIs.
The pilot fixture and setup_live helper supply synthetic directory members,
recordings and model plans for one owner and two delegates in temporary state.
Linked-task permissions, reply receipts and attachment visibility must remain
actor-scoped across manual confirmation and automatic recording dispatch.
"""
import re
from uuid import uuid4

from test_leader_console import ok, recording, upload
from test_live_model_author import setup_live
from test_personal_pilot import pilot

P='/api/v1/demo-mvp'
E='/api/v1/employee'
L='/api/v1/leader'


def test_report_confirmation_query_roles_and_automatic_linking(pilot,tmp_path):
    """Requests, replies and linked queries must preserve actor permissions and automatic dispatch semantics."""
    from app import demo_mvp as m, enterprise_directory as directory
    from app.delegate_grant import actor_id,key
    from app.models import Record
    from app.service import unpack
    from sqlalchemy import select

    def plan(source):
        """Return a synthetic report/confirmation/query action with an optional task-ID hint."""
        identifier=re.search(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}',source)
        category='query' if source.startswith('查询') else 'confirmation' if '确认' in source else 'report'
        return {'schema_version':'workbench.1','needs_attention':False,'actions':[{
            'category':category,'speech_act':'direct','task_text':{'query':'查询进度','report':'报告进度','confirmation':'确认核验结果'}[category],
            'assignee_mention':None if category=='query' else '李晓峰','department_mention':None,
            'due_text':None,'no_due':False,'target_task_hint':identifier[0] if identifier else None,
            'missing_fields':[],'evidence':[source]}]}
    cfg=pilot.cfg
    lab=setup_live(pilot,tmp_path,owner_recipient=True,plan_factory=plan,
                   extra_install_members=[{'userid':'synthetic-test-two','name':'合成测试二'}])
    owner=lab['c']
    stable_owner=directory.stable_id('user',cfg['organization_id'],cfg['owner_user_id'])
    natives=('synthetic-a','synthetic-test-two')
    with m.Session() as db:
        for slot,native in enumerate(natives,1):
            m._new(db,'personal_leader_grant',{'enabled':True,'actor_id':actor_id(cfg['organization_id'],native),
                   'name':native,'review_ref':'synthetic:kinds'},key(cfg,slot))
        db.commit()
    pilot.identity['user_id']=natives[0]
    bystander,_=pilot.login()
    pilot.identity['user_id']=natives[1]
    sender,_=pilot.login()

    def create(category,text,linked=None,client=sender,recipient=stable_owner):
        """Confirm a synthetic draft for the chosen actor/recipient and return response, URL and payload."""
        draft=ok(pilot.draft(client,text=text)[0])
        payload={'idempotency_key':uuid4().hex,'version':draft['version'],'manual_text_usable':True,
                 'actions':[{'action_id':draft['actions'][0]['action_id'],'category':category,
                    'title':'合成事项','assignee_id':recipient if category!='query' else None,
                    'no_due':True,'notify':False,'linked_task_id':linked}]}
        path=P+'/inputs/'+draft['id']+'/confirm'
        return client.post(path,json=payload),path,payload

    original=ok(create('execution','请李晓峰完成合成检查。')[0])['results'][0]['task_id']
    report,path,body=create('report','李晓峰明天下午报告进度。')
    resource=ok(report)['results'][0]['resource_id']
    assert ok(sender.post(path,json=body))==ok(report)
    report_view=ok(owner.get(E+'/requests/'+resource))
    assert report_view['request_kind']=='report' and report_view['linked_task_id'] is None
    assert resource in {item['id'] for item in ok(owner.get(E+'/requests'))['items']}
    assert resource in {item['task_id'] for item in ok(owner.get(E+'/messages'))['items']}
    # The third participant must not learn request existence through detail, reply or attachment routes.
    assert bystander.get(E+'/requests/'+resource).status_code==404
    from test_task_attachments import upload as upload_file
    assert upload_file(bystander,E,report_view)[1].status_code==404
    attachment=ok(upload_file(owner,E,report_view)[1])
    reply={'attachment_ids':[attachment['id']],'version':report_view['version'],'idempotency_key':uuid4().hex,'content':'合成反馈','result':'合成汇报结果'}
    assert bystander.post(E+'/requests/'+resource+'/reply',json=reply).status_code==404
    path=E+'/requests/'+resource+'/reply'
    answer=ok(owner.post(path,json=reply))
    assert ok(owner.post(path,json=reply))==answer
    assert ok(owner.get(E+'/requests/'+resource+'/reply-receipts/'+reply['idempotency_key']))==answer
    detail=ok(sender.get(L+'/tasks/'+resource))
    assert detail['reply']['result']=='合成汇报结果'
    assert detail['attachments'][0]['id']==attachment['id']
    assert bystander.get(detail['attachments'][0]['download_url']).status_code==404

    # An explicit link must preserve access checks on the original task as well as the request.
    linked_report=ok(create('report','请李晓峰报告任务 '+original+' 的进度。',original)[0])['results'][0]['resource_id']
    assert ok(owner.get(E+'/requests/'+linked_report))['linked_task_id']==original
    assert create('report','请李晓峰报告任务 '+original+' 的进度。',original,client=bystander)[0].status_code==404

    confirm=ok(create('confirmation','请李晓峰确认任务 '+original,original)[0])['results'][0]['resource_id']
    request=ok(owner.get(E+'/requests/'+confirm))
    assert request['linked_task_id']==original
    ok(owner.post(E+'/requests/'+confirm+'/reply',json={'version':request['version'],'idempotency_key':uuid4().hex,
       'content':'合成核实','confirmation_outcome':'confirmed'}))
    assert ok(sender.get(L+'/tasks/'+original))['report_history'][0]['request_id']==confirm
    assert ok(create('query','查询 '+original,original)[0])['results'][0]['resource_kind']=='query_receipt'
    assert create('query','查询 '+original,original,client=bystander)[0].status_code==404
    assert create('query','查询进度。')[0].status_code==422

    for category,source in [('report','请李晓峰报告进度。'),
                            ('confirmation','请李晓峰确认任务 '+original+'。'),
                            ('query','查询任务 '+original+'。')]:
        lab['texts'].append(source)
        clip=recording(sender)
        ok(upload(sender,clip))
        detail=ok(sender.get(L+'/recordings/'+clip['id']))
        assert detail['workflow']['state']=='succeeded',detail['workflow']
        if category=='query':
            assert detail['instruction']['query_receipts'][0]['task_id']==original
        else:
            assert detail['instruction']['resources'][0]['category']==category
            assert ok(owner.get(E+'/requests/'+detail['instruction']['resources'][0]['resource_id']))['linked_task_id']==(
                original if category=='confirmation' else None)
    with m.Session() as db:
        events=[unpack(row) for row in db.scalars(select(Record).where(Record.kind=='mvp_notice'))]
        matching=[event for event in events if event.get('task_id')==resource and event.get('owner_push_outbox')]
        assert {item['event_type'] for item in matching}=={'assignment','submitted'}
        assert {item['recipient_stable_id'] for item in matching}=={
            stable_owner,directory.stable_id('user',cfg['organization_id'],natives[1])}
