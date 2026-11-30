"""Test three-person grant paths through the paired personal task APIs.
The pilot fixture and setup_live helper fake directory, audio and model transport.
Synthetic owner/delegate clients exercise cross-person routing and stale drafts.
Directory re-review must preserve input identity, avoid dispatching, and refuse
recordings whose dispatch outcome is unknown.
"""
import asyncio
from uuid import uuid4

from test_leader_console import ok, recording, upload
from test_live_model_author import setup_live
from test_personal_pilot import pilot


def test_three_people_only_tasks_model_and_stale_draft_review(pilot,tmp_path):
    """Three actors must route tasks correctly, reject outsiders and safely re-review stale drafts."""
    from app import demo_mvp as m, enterprise_directory as directory
    from app.delegate_grant import actor_id, key
    from app.personal_policy import scope_hash
    from app.owner_push import context
    from app.task_events import route
    from app.models import Record
    from app.service import unpack

    extra=[{'userid':'synthetic-test-two','name':'合成测试二'}]
    lab=setup_live(pilot,tmp_path,owner_recipient=True,extra_install_members=extra)
    cfg=pilot.cfg
    natives=[cfg['owner_user_id'],'synthetic-a','synthetic-test-two']
    actors=['pilot-owner',*(actor_id(cfg['organization_id'],native) for native in natives[1:])]
    ids=[directory.stable_id('user',cfg['organization_id'],native) for native in natives]
    names=['李晓峰','王志明','合成测试二']
    with m.Session() as db:
        for slot in (1,2):
            m._new(db,'personal_leader_grant',{'enabled':True,'actor_id':actors[slot],'name':names[slot],
                   'review_ref':'synthetic:three-person'},key(cfg,slot))
        db.commit()
    clients=[lab['c']]
    for native in natives[1:]:
        pilot.identity['user_id']=native
        clients.append(pilot.login()[0])
    for i,c in enumerate(clients):
        people=ok(c.get('/api/v1/leader/employees'))
        assert set(ids) <= {p['id'] for p in people['items']}
        assert {p['id'] for p in people['items']}==set(ids)|{directory.stable_id('user',cfg['organization_id'],'synthetic-b')}
        assert ok(c.get('/api/v1/employee/session'))['user']['id']==ids[i]
    # Full open permits present directory members; synthetic-b is present in
    # ApprovedDirectory. Use an identity absent from the roster to keep the
    # fourth-person refusal assertion meaningful.
    pilot.identity['user_id']='synthetic-absent-fourth'
    unknown,boot=pilot.bootstrap()
    assert unknown.post('/api/v1/auth/dingtalk',json={'code':'synthetic-fourth','login_nonce':boot['login_nonce']}).status_code==403

    def draft(client,text):
        """Return a successfully created synthetic draft for the supplied client and text."""
        return ok(pilot.draft(client,text=text)[0])

    def confirmation(item,employee):
        """Build a versioned execution confirmation addressed to one synthetic employee."""
        return {'idempotency_key':uuid4().hex,'version':item['version'],'manual_text_usable':True,
                'actions':[{'action_id':item['actions'][0]['action_id'],'category':'execution',
                'title':'合成复核','assignee_id':employee,'no_due':True,'notify':False}]}

    def issue(client,item,recipient):
        """Submit a draft confirmation from the chosen client to the chosen recipient."""
        return client.post('/api/v1/demo-mvp/inputs/'+item['id']+'/confirm',json=confirmation(item,recipient))

    for i,sender in enumerate(clients):
        for j,receiver in enumerate(clients):
            if i==j:continue
            person='安装部王志明' if j==1 else names[j]
            item=draft(sender,'请'+person+'完成合成复核。')
            assert issue(sender,item,ids[i]).status_code==422
            task=ok(issue(sender,item,ids[j]))['results'][0]['task_id']
            assert ok(receiver.get('/api/v1/employee/tasks/'+task))['created_by']['id']==actors[i]
            # With distinct indices in a three-client list, 3-i-j identifies the uninvolved third actor.
            assert clients[3-i-j].get('/api/v1/employee/tasks/'+task).status_code==404
            with m.Session() as db:
                value=unpack(db.get(Record,task))
                _,_,_,owner=context()
                assert route(db,cfg,owner,value,'employee')[1]==ids[j]
                assert route(db,cfg,owner,value,'leader')[1]==ids[i]

    third=clients[2]
    lab['texts'].append('请李晓峰完成合成检查。')
    clip=recording(third)
    ok(upload(third,clip))
    actual=ok(third.get('/api/v1/leader/recordings/'+clip['id']))
    assert actual['workflow']['state']=='succeeded',actual['workflow']
    assert actual['instruction']['resources'][0]['assignee']['id']==ids[0]
    assert len(lab['calls'])==1

    # Rebind one stale draft in place. No task or provider call is made by re-review.
    item=draft(third,'请李晓峰完成合成复核。')
    with m.Session() as db:
        row=db.get(Record,item['id'])
        data=unpack(row);data['directory_binding']['roster_revision']='0'*64
        m._cas(db,row,row.version,data);db.commit()
    old=ok(third.get('/api/v1/demo-mvp/inputs/'+item['id']))
    assert issue(third,old,ids[0]).status_code==409
    endpoint='/api/v1/demo-mvp/inputs/'+item['id']+'/review-directory'
    assert clients[0].post(endpoint,json={'idempotency_key':uuid4().hex,'version':old['version']}).status_code==404
    request={'idempotency_key':uuid4().hex,'version':old['version']}
    reviewed=ok(third.post(endpoint,json=request))
    assert ok(third.post(endpoint,json=request))==reviewed
    assert reviewed['id']==old['id'] and reviewed['text']==old['text'] and reviewed['results']==[]
    assert len(lab['calls'])==1
    assert ok(issue(third,reviewed,ids[0]))['state']=='confirmed'

    # A linked recording with an unknown outcome keeps its old draft binding.
    linked=draft(third,'请李晓峰完成另一条合成复核。')
    with m.Session() as db:
        draft_row=db.get(Record,linked['id'])
        raw=unpack(draft_row)
        source=m._new(db,'leader_recording',{'created_by':m.actor({'id':actors[2],'name':names[2]}),
                      'input_id':linked['id'],'workflow':{'state':'unknown'}})
        raw['recording_id']=source.id
        raw['directory_binding']['roster_revision']='1'*64
        m._cas(db,draft_row,draft_row.version,raw)
        db.commit()
        version=draft_row.version
    endpoint='/api/v1/demo-mvp/inputs/'+linked['id']+'/review-directory'
    blocked=third.post(endpoint,json={'idempotency_key':uuid4().hex,'version':version})
    assert blocked.status_code==409 and 'DIRECTORY_REVIEW_RECORDING_NOT_SAFE' in blocked.text
    assert ok(third.get('/api/v1/demo-mvp/inputs/'+linked['id']))['directory_binding']['roster_revision']=='1'*64
