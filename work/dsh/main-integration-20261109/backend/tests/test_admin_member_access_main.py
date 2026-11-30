"""Test that directory discovery alone never grants member access.
Synthetic pilot/admin fixtures publish directory snapshots and approval settings.
Admin reads must not write policies or silently widen login and assignment rights.
"""
import json
from test_admin_center import admin, A, ok
from test_personal_pilot import pilot
from test_admin_policy_gate import prepare_directory

def test_approval_gate_keeps_directory_closed_until_explicit_enable(admin):
    """Verify directory discovery and admin reads do not open login or implicitly approve members."""
    pilot,c=admin
    ok(c.put(A+'/settings',json={'version':0,'require_approval':True}))
    from app import demo_mvp as m
    from app.delegate_grant import KIND,key,actor_id
    from app.models import Session,Record
    from app.admin_center import assignable
    from sqlalchemy import select
    users=[(pilot.cfg['owner_user_id'],'合成本人'),('peer1','合成甲'),('peer2','合成乙')]+[(f'user{i}',f'合成员工{i}') for i in range(50)]
    ids=prepare_directory(pilot,users)
    with Session() as db:
        for slot,native in enumerate(('peer1','peer2'),1):m._new(db,KIND,{'enabled':True,'actor_id':actor_id(pilot.cfg['organization_id'],native),'name':native},key(pilot.cfg,slot))
        db.commit()
        # Compare full rows so policy projections cannot hide writes behind unchanged counts.
        before=[(r.id,r.version,r.data) for r in db.scalars(select(Record).order_by(Record.id))]
        assert assignable(db,ids['user1']) is False
        assert assignable(db,ids['peer1']) is True
    result=ok(c.get(A+'/members?page_size=100'))
    assert result['counts']['login_enabled']==1
    assert result['counts']['active']==3 and result['counts']['pending']==50
    assert result['counts']['assignable']==3
    assert sum(x['login_enabled'] for x in result['items'])==1
    with Session() as db:assert before==[(r.id,r.version,r.data) for r in db.scalars(select(Record).order_by(Record.id))]
    item=next(x for x in result['items'] if x['id']==ids['user1'])
    updated=ok(c.patch(A+'/members/'+item['id'],json={'version':0,'enabled':True}))['item']
    # Assignment approval and permission to log in are separate gates.
    assert updated['assignable'] is True and updated['login_enabled'] is False
    assert ok(c.get(A+'/members'))['counts']['login_enabled']==1

def test_enabling_approval_does_not_grandfather_unapproved_directory(admin):
    """Verify enabling approval closes assignment access for directory members without explicit policies."""
    pilot,c=admin
    ids=prepare_directory(pilot,[('unknown','合成未授权')])
    ok(c.put(A+'/settings',json={'version':0,'require_approval':False}))
    from app.models import Session
    from app.admin_center import assignable
    with Session() as db:assert assignable(db,ids['unknown']) is True
    ok(c.put(A+'/settings',json={'version':1,'require_approval':True}))
    with Session() as db:assert assignable(db,ids['unknown']) is False
    data=ok(c.get(A+'/members'))
    person=next(x for x in data['items'] if x['id']==ids['unknown'])
    assert person['status']=='pending' and person['policy_version']==0 and not person['login_enabled']
