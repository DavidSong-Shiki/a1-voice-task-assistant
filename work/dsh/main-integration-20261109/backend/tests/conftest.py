"""Shared pytest fixtures initialize one private trial engine and state per process.
Tests use generated accounts and FastAPI clients without a product bypass.
The call hook removes stale roster and push grants from prior policy generations.
"""
import json
import os
import pytest

@pytest.fixture(scope='session')
def state(tmp_path_factory):
    """Create the process-wide private trial state and initialize its generated credentials."""
    root=tmp_path_factory.mktemp('trial-auth')
    root.chmod(0o700)
    for part in ('data','config','logs','backups'):(root/part).mkdir(mode=0o700)
    manifest={'format_version':1,'schema_version':1,'app_snapshot_version':1,'instance_id':'trial-author-instance','source_kind':'local_trial'}
    (root/'state.json').write_text(json.dumps(manifest));(root/'state.json').chmod(0o600)
    os.environ.update(TRIAL_STATE_DIR=str(root),TRIAL_DATABASE_PATH=str(root/'data/trial.sqlite3'),TRIAL_INSTANCE_ID=manifest['instance_id'],TRIAL_ALLOWED_ORIGINS='http://testserver',TRIAL_SECURE_COOKIES='false')
    from app.account_cli import initialize
    initialize(str(root))
    yield root

@pytest.fixture
def setup(state):
    """Reset business records and yield the app, login helper, credentials, and shared state."""
    from test_auth import PrivateAccount,PrivateAccounts
    from app.account_cli import initialize
    from app.models import Session,Record
    from app.demo_mvp import build_app
    from sqlalchemy import delete
    with Session() as db:db.execute(delete(Record));db.commit()
    # A prior failure-injection test deliberately removes this generated file.
    # Its absence is a valid teardown state; initialize still must create a new one.
    (state/'config/initial-credentials.json').unlink(missing_ok=True)
    initialize(str(state))
    credentials=PrivateAccounts(PrivateAccount(v) for v in json.loads((state/'config/initial-credentials.json').read_text())['accounts'])
    app=build_app(instance_id='trial-author-instance')
    from fastapi.testclient import TestClient
    clients=[]
    def login(subject):
        """Log in the requested fixture subject and return a CSRF-ready client and account."""
        account=next(v for v in credentials if v['subject_id']==subject)
        c=TestClient(app);clients.append(c)
        r=c.post('/api/v1/trial/auth/login',json={'username':account['username'],'password':account['password']})
        assert r.status_code==200
        c.headers['X-CSRF-Token']=r.json()['csrf_token']
        return c,account
    yield app,login,credentials,state
    for c in clients:c.close()


def pytest_runtest_call(item):
    """Prune session state left for a superseded personal-policy generation.

    Tests share one session state directory, and the pilot fixture publishes a new
    random policy generation per test. A roster or owner-push grant created by an
    earlier test is then stale by design: auth rejects the roster with
    ROSTER_AUTHORIZATION_CHANGED (409), and owner_push rejects the grant with
    POLICY_INVALID_OR_EXPIRED. This runs after fixtures (which publish the new
    generation) and before the test body, so no test inherits state it did not
    create itself.
    """
    root=os.environ.get('TRIAL_STATE_DIR')
    if not root:return
    from pathlib import Path
    state=Path(root);roster=state/'config/local-employee-roster.json';grant=state/'config/owner-push-policy.json'
    if not roster.exists() and not grant.exists():return
    try:generation=json.loads((state/'config/personal-policy.json').read_text())['generation']
    except (OSError,ValueError,KeyError):generation=None
    for path in (roster,grant):
        if not path.exists():continue
        if generation is None:path.unlink(missing_ok=True);continue
        try:value=json.loads(path.read_text())
        except (OSError,ValueError):path.unlink(missing_ok=True);continue
        if value.get('authorization_generation')!=generation:path.unlink(missing_ok=True)
