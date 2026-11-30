"""Only the new peer live model path, using MockTransport and synthetic text.
Test delegated recording dispatch through the live-model workflow adapter.
The setup_live fixture supplies synthetic text, fake ASR, and MockTransport; permission revocation and uncertain calls must not create or replay tasks.
"""
import asyncio
import hashlib

import pytest

from test_leader_console import ok, recording, upload
from test_live_model_author import setup_live
from test_personal_pilot import pilot


@pytest.mark.parametrize('case',['unique','ambiguous','outside','legacy','revoked','unknown'])
def test_peer_live_dispatch_bound_to_grant_and_exact_recipient(pilot,tmp_path,case):
    """Check delegated dispatch across unique, ambiguous, outside-recipient, legacy, revoked, and unknown cases."""
    from app import demo_mvp as m
    from app.delegate_grant import actor_id, lookup
    from app.models import Record
    from app.service import unpack
    from app.enterprise_directory import stable_id
    from app.personal_policy import scope_hash
    from app.voice_model import ModelError

    extra=[{'userid':'synthetic-homonym','name':'李晓峰'}] if case=='ambiguous' else []
    lab=setup_live(pilot,tmp_path,owner_recipient=True,extra_install_members=extra,
                   failure='timeout' if case=='unknown' else None)
    owner=lab['c']
    native='synthetic-a'
    identifier=actor_id(pilot.cfg['organization_id'],native)
    with m.Session() as db:
        m._new(db,'personal_leader_grant',{'enabled':True,'actor_id':identifier,'name':'合成委托方',
               'review_ref':'synthetic:peer-live'},scope_hash(pilot.cfg))
        db.commit()
    pilot.identity['user_id']=native
    peer,_=pilot.login()
    text='请李晓峰完成合成检查。' if case!='outside' else '请王志明完成合成检查。'
    # Specify a department so a different exact employee is unambiguous.
    if case=='outside':text='请采购部王志明完成合成检查。'
    lab['texts'].append(text)
    if case=='legacy':
        pilot.app.state.recording_analyzer=None
    if case=='revoked':
        adapter=pilot.app.state.recording_transcriber

        async def revoke_during_asr(request):
            """Disable the delegated grant after ASR and before the workflow can claim a model call."""
            result=await adapter(request)
            with m.Session() as db:
                grant=lookup(db,pilot.cfg)
                m._cas(db,grant,grant.version,{**unpack(grant),'enabled':False})
                db.commit()
            return result
        pilot.app.state.recording_transcriber=revoke_during_asr
    clip=recording(peer)
    ok(upload(peer,clip,key='synthetic-fixed-upload-key'))
    if case=='revoked':
        assert peer.get('/api/v1/leader/recordings/'+clip['id']).status_code==401
        with m.Session() as db:
            assert 'model_claim' not in unpack(db.get(Record,clip['id']))['workflow']
        assert not lab['calls']
        assert not ok(owner.get('/api/v1/employee/tasks'))['items']
        return
    detail=ok(peer.get('/api/v1/leader/recordings/'+clip['id']))
    tasks=ok(owner.get('/api/v1/employee/tasks'))['items']
    # A repeated upload key must reuse its attempt rather than restart ASR or duplicate tasks.
    if case=='unknown':
        assert detail['workflow']['state']=='unknown'
        ok(upload(peer,clip,key='synthetic-fixed-upload-key'))
        assert len(lab['calls'])==2 and len(lab['asr_calls'])==1 and not tasks
    elif case=='legacy':
        assert detail['workflow']['code']=='DELEGATE_MANUAL_CONFIRMATION_REQUIRED'
        request={'recording_id':clip['id'],'audio_sha256':detail['sha256'],'text':text,
                 'input_sha256':hashlib.sha256(text.encode()).hexdigest()}
        with pytest.raises(ModelError,match='LIVE_DELEGATE_CHECKPOINT_REQUIRED'):
            asyncio.run(lab['analyzer'](request))
        assert not lab['calls'] and not tasks
    elif case=='unique':
        assert detail['workflow']['state']=='succeeded',detail['workflow']
        assert len(tasks)==1 and tasks[0]['created_by']['id']==identifier
        assert tasks[0]['assignee']['id']==stable_id('user',pilot.cfg['organization_id'],pilot.cfg['owner_user_id'])
        assert tasks[0]['confirmation_method']=='automatic_workbench'
        assert len(lab['calls'])==1
    elif case=='outside':
        assert detail['workflow']['state']=='succeeded',detail['workflow']
        with m.Session() as db:
            created=[unpack(row) for row in db.query(Record).filter(Record.kind=='task').all()]
        assert len(created)==1 and created[0]['created_by']['id']==identifier
        assert created[0]['assignee']['id']==stable_id('user',pilot.cfg['organization_id'],'synthetic-b')
        assert not created[0].get('two_person_actor') and not created[0].get('trial_pair')
        assert not tasks and len(lab['calls'])==1
    else:
        assert detail['workflow']['state']=='needs_attention',detail['workflow']
        assert not tasks and len(lab['calls'])==1
