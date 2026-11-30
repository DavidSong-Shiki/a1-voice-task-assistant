"""Test unified workbench acknowledgment receipts and request attachments.
Employee fixtures, synthetic request records, and PDF upload helpers exercise
scoped readback, atomic replies, and idempotent mutations through backend APIs."""
from uuid import uuid4
from test_personal_pilot import pilot
from test_employee_owner import employee
from test_task_attachments import upload, PDF
from test_leader_console import ok
E='/api/v1/employee'
L='/api/v1/leader'

def request(employee,recipient=None,kind='report',schema=None):
 """Convert an isolated seeded task into a request with the requested recipient and schema."""
 from app import demo_mvp as m
 from app.models import Record
 seed=employee['seed'](recipient or employee['own'])
 with m.Session() as db:
  row=db.get(Record,seed['id']);value=m.unpack(row)
  row.kind='task_request'
  value.update(request_kind=kind,result_schema=schema or kind+'.v1',linked_task_id=None,reply=None)
  m._cas(db,row,row.version,value);db.commit()
 return ok(employee['c'].get(E+'/requests/'+seed['id'])) if recipient is None else seed

def test_ack_receipt_is_exact_scoped_and_read_only(employee):
 """Acknowledgment receipt reads match one committed key and cannot expose another task's receipt."""
 c=employee['c'];t=employee['seed']();key=str(uuid4())
 route=E+'/tasks/'+t['id']+'/ack-receipts/'+key
 assert c.get(route).status_code==404
 before=ok(c.get(E+'/tasks/'+t['id']))
 body={'version':t['version'],'idempotency_key':key}
 answer=ok(c.post(E+'/tasks/'+t['id']+'/ack',json=body))
 receipt=ok(c.get(route))
 assert receipt['state']=='committed' and receipt['idempotency_key']==key and receipt['response']==answer
 assert ok(c.get(E+'/tasks/'+t['id']))['version']==before['version']+1
 other=employee['seed'](employee['other'])
 assert c.get(route.replace(t['id'],other['id'])).status_code==404
 assert c.get(route.replace(key,str(uuid4()))).status_code==404

def test_request_attachment_scope_atomic_reply_and_readback(employee):
 """Replies bind only authorized attachments atomically and replay without duplicating results."""
 c=employee['c'];r=request(employee);foreign=request(employee,employee['other'])
 assert upload(c,E,foreign)[1].status_code==404
 url,uploaded=upload(c,E,r);file=ok(uploaded)
 assert c.get(url.replace(E,L)).status_code==404
 payload={'version':r['version'],'idempotency_key':str(uuid4()),'content':'合成汇报','result':'已核对','attachment_ids':[file['id']]}
 bad={**payload,'attachment_ids':[str(uuid4())]}
 assert c.post(E+'/requests/'+r['id']+'/reply',json=bad).status_code==404
 assert ok(c.get(E+'/requests/'+r['id']))['status']=='open'
 result=ok(c.post(E+'/requests/'+r['id']+'/reply',json=payload))
 assert ok(c.post(E+'/requests/'+r['id']+'/reply',json=payload))==result
 assert ok(c.get(E+'/requests/'+r['id']+'/reply-receipts/'+payload['idempotency_key']))==result
 for path in (E+'/requests/',L+'/tasks/'):
  detail=ok(c.get(path+r['id']))
  assert detail['attachments'][0]['id']==file['id']
  assert c.get(detail['attachments'][0]['download_url']).content==PDF
 assert c.delete(url).status_code==409
 assert c.get(url.replace(r['id'],foreign['id'])).status_code==404
