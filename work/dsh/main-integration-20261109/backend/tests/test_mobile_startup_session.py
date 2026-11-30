"""A warm session supplies the same memo namespace without login bootstrap.
Test the employee warm-session namespace returned by the startup API.
The synthetic employee fixture and an expired persisted session prove namespaces come from current authenticated server state.
"""
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_personal_pilot import pilot
from test_employee_owner import employee

def test_employee_warm_namespace_is_current_server_org_and_expired_session_rejected(employee):
 """Return the current organization/user namespace and omit it once the session expires."""
 from app import personal_auth as auth,demo_mvp as m
 from app.models import Session,Record
 from app.service import unpack
 c=employee['c'];response=c.get('/api/v1/employee/session');assert response.status_code==200
 data=response.json();leader=c.get('/api/v1/auth/session').json()
 assert data['organization']['id']==leader['organization']['id']==employee['pilot'].cfg['organization_id']
 # The namespace must use the configured organization, not the demo module default.
 assert data['organization']['id']!=m.ORG and data['user']['id']==employee['own']
 assert data['organization']['id']+':'+data['user']['id']==employee['pilot'].cfg['organization_id']+':'+employee['own']
 # A valid earlier response cannot supply a new namespace after expiry.
 with Session() as db:
  row=db.scalar(select(Record).where(Record.kind=='personal_session',Record.dedup==auth.sha(c.cookies[auth.SESSION])))
  value=unpack(row);value['expires_at']='2000-01-01T00:00:00+00:00';m._cas(db,row,row.version,value);db.commit()
 expired=c.get('/api/v1/employee/session');assert expired.status_code==401 and 'organization' not in expired.json()
