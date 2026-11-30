"""Test task attachment uploads, event binding, access checks and backup integrity.
The employee/pilot fixtures use temporary state; Pillow images, an in-memory PDF
and a minimal Office ZIP supply synthetic uploads to employee and leader APIs.
Staged files must remain role-scoped until committed to an event; retries must
preserve atomicity, and backups must exclude uncommitted uploads.
"""
from io import BytesIO
from urllib.parse import quote
from uuid import uuid4
import hashlib
import pytest

from PIL import Image
from test_employee_owner import employee, acknowledge, body
from test_personal_pilot import pilot
from test_leader_console import ok

E='/api/v1/employee'
L='/api/v1/leader'
P='/api/v1/demo-mvp'
_pdf=BytesIO()
Image.new('RGB',(1,1),'white').save(_pdf,format='PDF')
PDF=_pdf.getvalue()


def upload(c,role,t,data=PDF,name='合成验收.pdf',key=None):
    """Upload bytes under a role/task/idempotency key and return the URL and response."""
    url=f'{role}/tasks/{t["id"]}/attachments/{key or uuid4()}'
    return url,c.put(url,content=data,headers={'X-A1-Filename':quote(name,safe=''),
                                             'Content-Type':'application/octet-stream'})


@pytest.mark.parametrize("submit",[False,True])
def test_attachment_event_scope_and_atomic_retry(employee,submit):
    """Attachment events must bind atomically, deduplicate retries and enforce role/CSRF access."""
    c=employee['c'];t=acknowledge(c,employee['seed']())
    foreign=employee['seed'](employee['other'])
    assert upload(c,E,foreign)[1].status_code==404
    employee_url,staged=upload(c,E,t);a=ok(staged)
    token=c.headers.pop('X-CSRF-Token')
    try:
        assert upload(c,E,t)[1].status_code==403
        assert c.delete(employee_url).status_code==403
    finally:c.headers['X-CSRF-Token']=token
    leader_url=employee_url.replace(E,L)
    assert c.get(leader_url).status_code==404
    assert c.get(employee_url).content==PDF
    assert c.get(employee_url.replace(t['id'],foreign['id'])).status_code==404
    assert ok(c.get(f'{E}/tasks/{t["id"]}'))['attachments']==[]
    # The upload URL supplies a stable retry key; changing its bytes must conflict.
    key=employee_url.rsplit('/',1)[1]
    assert ok(upload(c,E,t,key=key)[1])['id']==a['id']
    assert upload(c,E,t,key=key,data=PDF+b' ')[1].status_code==409
    # Mixing a foreign-role staged file into one update must roll back the entire attachment bind.
    other_role=ok(upload(c,L,t,name='另一角色暂存.txt',data=b'Other role')[1])
    missing=body(t,submit_for_acceptance=submit,artifact='合成成果' if submit else None,attachment_ids=[a['id'],other_role['id']])
    update=f'{E}/tasks/{t["id"]}/progress'
    assert c.post(update,json=missing).status_code==404
    unchanged=ok(c.get(f'{E}/tasks/{t["id"]}'))
    assert unchanged['version']==t['version'] and unchanged['attachments']==[]
    assert c.get(employee_url).content==PDF
    valid={**missing,'attachment_ids':[a['id']]}
    submitted=ok(c.post(update,json=valid))
    assert ok(c.post(update,json=valid))==submitted
    assert c.delete(employee_url).status_code==409
    d=ok(c.get(f'{L}/tasks/{t["id"]}'))
    item,=d['attachments'];event,=d['attachment_events']
    assert item['event_id']==event['event_id'] and event['event_type']==('submitted' if submit else 'progress')
    assert event['attachment_ids']==[a['id']]
    response=c.get(leader_url)
    assert response.content==PDF and response.headers['content-type']=='application/octet-stream'
    assert response.headers['content-disposition'].startswith("attachment; filename*=UTF-8''")
    assert response.headers['cache-control']=='no-store'
    assert d['progress'][-1]['attachment_ids']==[a['id']]
    from app.enterprise_directory import authorize_all
    authorize_all(authorization_ref='synthetic:attachment-revoked',synthetic=False,enabled=False)
    assert c.get(employee_url).status_code==404
    assert c.get(leader_url).content==PDF


def test_leader_instruction_and_review_with_backup_restore(employee,tmp_path):
    """Committed instruction/review files must survive backup while staged or tampered files fail rules."""
    from app.personal_backup import backup_personal,validate_backup_personal,restore_personal
    from tools.state_cli import StateError
    c=employee['c'];t=acknowledge(c,employee['seed']());url=f'{L}/tasks/{t["id"]}'
    before=ok(c.get(L+'/revision'))
    instruction=ok(upload(c,L,t,name='补充说明.txt',data=b'Instructions')[1])
    review=ok(upload(c,L,t,name='验收说明.txt',data=b'Review')[1])
    staged=ok(upload(c,L,t,name='未提交.txt',data=b'Staged')[1])
    message={'version':t['version'],'idempotency_key':str(uuid4()),'kind':'supplemental_instruction',
             'content':'请复核附件','attachment_ids':[instruction['id']]}
    assert ok(c.get(L+'/revision'))==before
    sent=ok(c.post(url+'/messages',json=message))
    assert ok(c.get(L+'/revision'))!=before
    assert ok(c.get(url))['version']==t['version']
    assert ok(c.post(url+'/messages',json=message))==sent
    t=ok(c.post(f'{E}/tasks/{t["id"]}/progress',json=body(t,submit_for_acceptance=True,artifact='合成成果')))
    checked=ok(c.post(f'{P}/tasks/{t["id"]}/review',json={
        'version':t['version'],'idempotency_key':str(uuid4()),'decision':'accept',
        'reason':'合成验收通过','attachment_ids':[review['id']]}))
    assert checked['reviews'][-1]['attachment_ids']==[review['id']]
    d=ok(c.get(f'{E}/tasks/{t["id"]}'))
    events={event['event_type']:event for event in d['attachment_events']}
    assert events['supplemental_instruction']['event_id']==sent['event_id']
    assert events['supplemental_instruction']['text']=='请复核附件'
    assert events['accepted']['attachment_ids']==[review['id']]
    assert {a['id'] for a in d['attachments']}=={instruction['id'],review['id']}
    for a in d['attachments']:assert c.get(a['download_url']).status_code==200
    pilot=employee['pilot'];backup=tmp_path/'backup';restored=tmp_path/'restored'
    backup_personal(pilot.state,backup,private_config=pilot.private_config)
    validate_backup_personal(backup,private_config=pilot.private_config)
    restore_personal(backup,restored,private_config=pilot.private_config)
    assert {p.name for p in (restored/'media').iterdir()}=={
        f'{a["id"]}-{a["sha256"]}.attachment' for a in d['attachments']}
    assert not any(staged['id'] in p.name for p in (backup/'media').iterdir())
    # A copied database alone is insufficient: validation must also verify committed media hashes.
    blob=next((backup/'media').iterdir());blob.write_bytes(b'tampered')
    with pytest.raises(StateError,match='MEDIA_INTEGRITY_FAILED'):
        validate_backup_personal(backup,private_config=pilot.private_config)


def test_photo_orientation_compression_format_limits_and_expiry(employee,monkeypatch):
    """Photos must normalize orientation and obey format/size limits and staged-file expiry."""
    from app import task_attachments as storage
    from app.models import Record,Session
    from app.service import unpack
    c=employee['c'];t=employee['seed']()
    caps=ok(c.get(E+'/attachments/capabilities'))
    assert caps['max_document_bytes']==20*1024*1024 and caps['max_files']==9 and caps['heic_supported'] is True
    assert upload(c,E,t,name='iphone.heic')[1].json()['error']['code']=='ATTACHMENT_FORMAT_INVALID'
    assert upload(c,E,t,name='photo.jpg')[1].json()['error']['code']=='ATTACHMENT_FORMAT_INVALID'
    assert upload(c,E,t,name='../bad.pdf')[1].status_code==422
    # EXIF orientation 6 rotates the landscape input into a portrait before resizing.
    image=Image.new('RGB',(2400,1200),'red');exif=image.getexif();exif[274]=6
    data=BytesIO();image.save(data,format='JPEG',exif=exif)
    raw=data.getvalue()
    url,r=upload(c,E,t,name='原图.jpg',data=raw);a=ok(r)
    stored=c.get(url).content
    with Image.open(BytesIO(stored)) as result:
        assert result.size==(1024,2048) and not result.getexif()
    assert len(stored)<=2*1024*1024 and a['sha256']==hashlib.sha256(stored).hexdigest()
    assert a['original_byte_size']==len(raw)
    monkeypatch.setenv('TASK_ATTACHMENT_PHOTO_OUTPUT_BYTES','1')
    assert upload(c,E,t,name='too-small-target.jpg',data=raw)[1].json()['error']['code']=='ATTACHMENT_IMAGE_COMPRESSION_FAILED'
    monkeypatch.setenv('TASK_ATTACHMENT_DOCUMENT_BYTES','10')
    assert upload(c,E,t)[1].status_code==413
    stream=(chunk for chunk in (b'123456',b'789012'))
    assert upload(c,E,t,name='stream.txt',data=stream)[1].status_code==413
    monkeypatch.setenv('TASK_ATTACHMENT_TOTAL_INPUT_BYTES','10')
    assert upload(c,E,t,name='short.txt',data=b'a')[1].json()['error']['code']=='ATTACHMENT_TOTAL_LIMIT'
    monkeypatch.setenv('TASK_ATTACHMENT_PHOTO_PIXELS','100')
    assert upload(c,E,t,name='large.jpg',data=raw)[1].json()['error']['code']=='ATTACHMENT_IMAGE_LIMIT'
    # Advance beyond staged retention without waiting so cleanup must discard uncommitted media.
    monkeypatch.setattr(storage.time,'time',lambda:10**12)
    storage.cleanup()
    with Session() as db:
        record=unpack(db.get(Record,a['id']))
        assert record['state']=='discarded'
    assert not any(storage.FILE.fullmatch(p.name) for p in storage.media().iterdir())


def test_office_package_type_must_match_the_declared_extension(employee):
    """Office uploads must match package types, and malformed PDF bytes must be rejected."""
    from zipfile import ZipFile
    c=employee['c'];t=employee['seed']()
    package=BytesIO()
    with ZipFile(package,'w') as z:
        z.writestr('[Content_Types].xml','<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                   '</Types>')
        z.writestr('word/document.xml','<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"/>')
    raw=package.getvalue()
    assert upload(c,E,t,name='报告.docx',data=raw)[1].status_code==200
    assert upload(c,E,t,name='假表格.xlsx',data=raw)[1].json()['error']['code']=='ATTACHMENT_FORMAT_INVALID'
    assert upload(c,E,t,name='假PDF.pdf',data=b'%PDF-1.4\nfoo\n%%EOF')[1].json()['error']['code']=='ATTACHMENT_FORMAT_INVALID'
