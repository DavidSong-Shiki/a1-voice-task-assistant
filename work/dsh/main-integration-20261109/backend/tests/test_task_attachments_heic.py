"""Test HEIC/HEIF decoding and attachment permissions through the paired task APIs.
The employee fixture supplies temporary synthetic tasks; checked-in HEIC samples
cover orientation, embedded thumbnails, multiple images and malformed containers.
Only valid primary images may become normalized JPEG attachments; decoder
availability and input limits must be reflected in capabilities and rejection codes.
"""
from io import BytesIO
from pathlib import Path

from PIL import Image
import pytest

from test_employee_owner import acknowledge, body, employee
from test_leader_console import ok
from test_personal_pilot import pilot
from test_task_attachments import E, L, upload

FIXTURES = Path(__file__).parent/'fixtures/heic'


@pytest.mark.parametrize('extension',['heic','heif'])
def test_heif_primary_orientation_thumbnail_and_cross_role_download(employee,extension):
    """HEIF uploads must normalize the primary image and expose it cross-role only after commit."""
    c=employee['c']
    task=acknowledge(c,employee['seed']())
    caps=ok(c.get(E+'/attachments/capabilities'))
    assert caps['heic_supported'] and {'heic','heif'}<=set(caps['allowed_extensions'])
    raw=(FIXTURES/'oriented-with-thumbnail.heic').read_bytes()
    from pillow_heif import open_heif,options
    previous=options.THUMBNAILS
    try:
        # Expose embedded thumbnails to prove they are not treated as extra primary images.
        options.THUMBNAILS=True
        source=open_heif(raw)
        assert len(source)==1 and source.info['thumbnails'] and source.size==(1200,2400)
    finally:
        options.THUMBNAILS=previous
    url,response=upload(c,E,task,data=raw,name='现场.'+extension)
    result=ok(response)
    assert result['filename']=='现场.jpg' and result['media_type']=='image/jpeg'
    assert result['original_byte_size']==len(raw)
    assert result['byte_size']<=2*1024*1024
    assert c.get(url.replace(E,L)).status_code==404
    other=employee['seed'](employee['other'])
    assert upload(c,E,other,data=raw,name='现场.'+extension)[1].status_code==404
    token=c.headers.pop('X-CSRF-Token')
    try:assert upload(c,E,task,data=raw,name='现场.'+extension)[1].status_code==403
    finally:c.headers['X-CSRF-Token']=token
    update=body(task,progress_percent=20,attachment_ids=[result['id']])
    ok(c.post(f'{E}/tasks/{task["id"]}/progress',json=update))
    downloaded=c.get(url.replace(E,L))
    assert downloaded.status_code==200 and downloaded.headers['Content-Type']=='image/jpeg'
    with Image.open(BytesIO(downloaded.content)) as photo:
        assert photo.format=='JPEG' and photo.size==(1024,2048) and not photo.getexif()
        # Color positions verify the decoded orientation, which dimensions alone cannot establish.
        red=photo.getpixel((512,128))
        blue=photo.getpixel((512,1920))
        assert red[0]>200 and red[2]<30 and blue[2]>200 and blue[0]<30


def test_heif_rejects_bad_multiple_track_and_limit(employee,monkeypatch):
    """Malformed, multi-image, track-bearing or oversized HEIF inputs must create no attachment rows."""
    c=employee['c']
    task=employee['seed']()
    sample=(FIXTURES/'oriented-with-thumbnail.heic').read_bytes()
    multi=(FIXTURES/'multiple.heic').read_bytes()
    # Truncation, multiple primary images and a movie track must all fail before persistence.
    for raw in (sample[:120],multi,sample+b'\x00\x00\x00\x08moov'):
        response=upload(c,E,task,data=raw,name='bad.heic')[1]
        assert response.status_code==422 and response.json()['error']['code']=='ATTACHMENT_FORMAT_INVALID'
    monkeypatch.setenv('TASK_ATTACHMENT_PHOTO_PIXELS','100')
    response=upload(c,E,task,data=sample,name='pixels.heic')[1]
    assert response.status_code==422 and response.json()['error']['code']=='ATTACHMENT_IMAGE_LIMIT'
    monkeypatch.setenv('TASK_ATTACHMENT_PHOTO_INPUT_BYTES','128')
    response=upload(c,E,task,data=sample,name='bytes.heif')[1]
    assert response.status_code==413 and response.json()['error']['code']=='ATTACHMENT_TOO_LARGE'
    from app.models import Session,Record
    from sqlalchemy import select
    with Session() as db:
        assert db.scalar(select(Record.id).where(Record.kind=='task_attachment')) is None


def test_heic_capability_is_false_without_decoder(employee,monkeypatch):
    """A missing decoder must hide HEIC capability and reject HEIC uploads as unsupported."""
    from app import task_attachments
    monkeypatch.setattr(task_attachments,'heic_decoder_available',lambda:False)
    c=employee['c']
    caps=ok(c.get(L+'/attachments/capabilities'))
    assert not caps['heic_supported'] and not ({'heic','heif'}&set(caps['allowed_extensions']))
    response=upload(c,L,employee['seed'](),data=b'example',name='sample.heic')[1]
    assert response.status_code==415 and response.json()['error']['code']=='ATTACHMENT_HEIC_UNSUPPORTED'
