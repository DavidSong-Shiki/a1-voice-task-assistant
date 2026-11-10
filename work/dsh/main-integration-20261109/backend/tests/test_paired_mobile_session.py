"""The paired personal workspace keeps verified display and mobile capture."""
from test_employee_owner import employee
from test_personal_pilot import pilot
from test_leader_console import ok


def test_paired_identity_and_capture_capability(employee):
    from app import demo_mvp as m
    from app.delegate_grant import actor_for_employee
    from app.personal_policy import scope_hash

    owner=employee['c']
    lab=employee['pilot']
    # The personal configuration label differs from the verified employee name.
    assert lab.cfg['display_name']!='合成本人'
    peer_actor=actor_for_employee(employee['other'])
    with m.Session() as db:
        m._new(db,'personal_leader_grant',{'enabled':True,'actor_id':peer_actor,'name':'其他合成员工'},
               scope_hash(lab.cfg))
        db.commit()
    lab.identity['user_id']='OTHER-SYNTHETIC-USER'
    peer,login=lab.login()
    assert ok(login)['user']['display_name']=='其他合成员工'
    for client,identifier,name in ((owner,'pilot-owner','合成本人'),(peer,peer_actor,'其他合成员工')):
        session=ok(client.get('/api/v1/auth/session'))
        config=ok(client.get('/api/v1/leader/config'))
        for payload in (session,config):
            assert payload['user']['id']==identifier
            assert payload['user']['name']==payload['user']['display_name']==name
            assert payload['features']['browser_recording'] is True
            assert payload['features']['audio_upload'] is True
        assert config['scope']['assignment']=='counterpart_only'
    assert ok(peer.get('/api/v1/leader/config'))['workflow']['automatic_dispatch_blocked_code']=='DELEGATE_MANUAL_CONFIRMATION_REQUIRED'
    lab.identity['user_id']='SYNTHETIC-OUTSIDER'
    outsider,bootstrap=lab.bootstrap()
    assert outsider.post('/api/v1/auth/dingtalk',json={
        'code':'ungranted-synthetic-code','login_nonce':bootstrap['login_nonce']}).status_code==403
