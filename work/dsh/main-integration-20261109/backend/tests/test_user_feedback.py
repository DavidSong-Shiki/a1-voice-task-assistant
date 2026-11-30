"""Exercise feedback submission, file lifecycle, and administrator review APIs.
Personal-pilot and member fixtures supply isolated identities; generated images,
video signatures, and held upload streams cover format, privacy, and capacity rules."""
import os
from io import BytesIO
from urllib.parse import quote
from uuid import uuid4
from PIL import Image
from sqlalchemy import select
from test_personal_pilot import pilot
from test_member_full_open import members, login
from test_admin_center import grant
from test_leader_console import ok
from app_visibility_fake import visibility_fake

F = '/api/v1/feedback'
A = '/api/v1/admin/feedback'
MP4 = b'\x00\x00\x00\x18ftypisomvideo'
WEBM = b'\x1a\x45\xdf\xa3video'


def upload(c, data=b'feedback', name='合成.txt', key=None):
    """Stage synthetic feedback bytes with an encoded filename and optional fixed upload identifier."""
    return c.put(F + '/files/' + (key or str(uuid4())), content=data,
                 headers={'X-A1-Filename': quote(name, safe=''), 'Content-Type': 'application/octet-stream'})


def submit(c, text='合成问题', ids=None, key=None, **extra):
    """Submit feedback text and staged file identifiers with an optional replay key."""
    return c.post(F, json={'idempotency_key': key or uuid4().hex, 'text': text,
                          'file_ids': ids or [], 'context': {}, **extra})


def test_roles_submit_and_privacy(members, visibility_fake):
    """Authorized roles submit private feedback while foreign files, admin reads, and anonymous access fail."""
    from test_admin_delegate_grant import enable
    lab = members
    owner = login(lab, lab['pilot'].cfg['owner_user_id'])
    grant(lab['pilot'])
    member = login(lab, 'MEMBER-A')
    identifier = lab['ids']['MEMBER-B']
    enable(owner, identifier)
    ok(owner.post('/api/v1/admin/members/' + identifier + '/delegate/grant', json={
        'version': 0, 'idempotency_key': uuid4().hex}))
    delegate = login(lab, 'MEMBER-B')
    assert ok(delegate.get('/api/v1/auth/session'))['user']['access_scope'] == 'delegated_owner_recipient'
    for client in (owner, member, delegate):
        caps = client.get(F + '/capabilities')
        assert caps.headers['cache-control'] == 'no-store'
        assert ok(caps)['max_videos'] == 3
        staged = ok(upload(client))
        response = submit(client, ids=[staged['id']])
        assert response.status_code == 201, response.text
        assert response.headers['cache-control'] == 'no-store'
        assert [r['id'] for r in ok(client.get(F + '/mine'))['items']] == [response.json()['id']]
    assert member.get(A).status_code == 403
    assert delegate.get(A).status_code == 403
    foreign = ok(upload(owner))
    assert submit(member, ids=[foreign['id']]).status_code == 400
    assert member.delete(F + '/files/' + foreign['id']).status_code == 404
    assert upload(member, key=foreign['id']).status_code == 404
    assert ok(owner.delete(F + '/files/' + foreign['id']))['state'] == 'discarded'
    anonymous = lab['pilot'].client()
    for response in (anonymous.get(F + '/capabilities'), upload(anonymous), submit(anonymous)):
        assert response.status_code == 401


def test_formats_limits_replay_cleanup_and_admin(pilot, monkeypatch):
    """Feedback enforces media limits, replay and version rules, cleanup, and audited administrator handling."""
    from app import user_feedback as f, demo_mvp as m
    from app.models import Session, Record
    from app.service import unpack
    from test_state_validator_app_writes import _validate_state
    client, _ = pilot.login()
    grant(pilot)
    photo = BytesIO()
    Image.new('RGBA', (8, 8), (255, 0, 0, 128)).save(photo, format='PNG')
    identifier = str(uuid4())
    image = ok(upload(client, photo.getvalue(), '图.png', identifier))
    assert image['media_type'] == 'image/jpeg'
    assert ok(upload(client, photo.getvalue(), '图.png', identifier)) == image
    conflict = upload(client, b'different', '图.txt', identifier)
    assert conflict.status_code == 409 and conflict.json()['error']['code'] == 'FEEDBACK_FILE_CONFLICT'
    with Session() as db:
        data = unpack(db.get(Record, identifier))
    path = f.folder() / data['storage_name']
    assert path.read_bytes().startswith(b'\xff\xd8')
    # POSIX mode bits do not express the Windows ACL contract.
    if os.name != 'nt':
        assert path.stat().st_mode & 0o777 == 0o600 and f.folder().stat().st_mode & 0o777 == 0o700
    videos = [ok(upload(client, MP4, '片.mp4')), ok(upload(client, WEBM, '片.webm')),
              ok(upload(client, MP4, '片.mov')), ok(upload(client, MP4, '片.m4v'))]
    bad = upload(client, b'not video', 'fake.mp4')
    assert bad.status_code == 415 and bad.json()['error']['code'] == 'FEEDBACK_FILE_TYPE_UNSUPPORTED'
    monkeypatch.setattr(f, 'VIDEO_BYTES', 8)
    too_big = upload(client, MP4, 'large.mp4')
    assert too_big.status_code == 413 and too_big.json()['error']['code'] == 'FEEDBACK_FILE_TOO_LARGE'
    monkeypatch.setattr(f, 'VIDEO_BYTES', 100 * 1024**2)
    assert submit(client, ids=[v['id'] for v in videos]).status_code == 400
    empty = submit(client, text='  ')
    assert empty.status_code == 400 and empty.json()['error']['code'] == 'FEEDBACK_EMPTY'
    ids = [image['id'], *[v['id'] for v in videos[:3]]]
    key = uuid4().hex
    response = submit(client, text='  合成问题  ', ids=ids, key=key)
    assert response.status_code == 201, response.text
    result = response.json()
    assert submit(client, ids=ids, key=key).json() == result
    changed = submit(client, text='different', ids=ids, key=key)
    assert changed.status_code == 409 and changed.json()['error']['code'] == 'IDEMPOTENCY_CONFLICT'
    assert client.delete(F + '/files/' + image['id']).status_code == 409
    assert submit(client, ids=ids).status_code == 400
    assert ok(client.get(A + '/summary')) == {'open_count': 1}
    listing = ok(client.get(A))
    assert listing['items'][0]['file_counts'] == {'photo': 1, 'video': 3, 'document': 0}
    assert ok(client.get(A + '?q=missing'))['items'] == []
    url = A + '/' + result['id']
    detail = ok(client.get(url))
    assert detail['version'] == 1 and detail['text'] == '合成问题'
    stream = client.get(url + '/files/' + videos[0]['id'])
    assert stream.content == MP4 and stream.headers['content-disposition'].startswith("inline; filename*=UTF-8''")
    assert stream.headers['x-content-type-options'] == 'nosniff' and stream.headers['cache-control'] == 'private, no-store'
    partial = client.get(url + '/files/' + videos[0]['id'], headers={'Range': 'bytes=4-7'})
    assert partial.status_code == 206 and partial.content == b'ftyp'
    assert client.get(url + '/files/' + videos[3]['id']).status_code == 404
    handled = ok(client.post(url + '/status', json={'version': 1, 'status': 'resolved', 'note': '已检查'}))
    assert handled['status'] == 'resolved' and handled['version'] == 2 and handled['handled_by']['id'] == 'pilot-owner'
    stale = client.post(url + '/status', json={'version': 1, 'status': 'open'})
    assert stale.status_code == 409 and stale.json()['error']['code'] == 'VERSION_CONFLICT'
    assert ok(client.get(A + '/summary')) == {'open_count': 0}
    assert ok(client.get(A))['items'] == []
    assert len(ok(client.get(A + '?status=resolved'))['items']) == 1
    assert ok(client.get(F + '/mine'))['items'][0]['admin_note'] == '已检查'
    assert ok(client.post(url + '/status', json={'version': 2, 'status': 'open'}))['status'] == 'open'
    with Session() as db:
        row = db.get(Record, videos[3]['id'])
        value = unpack(row)
        expired_path = f.folder() / value['storage_name']
        value['expires_at'] = 0
        row.data = m.canonical(value)
        db.commit()
    ok(upload(client))
    assert not expired_path.exists()
    with Session() as db:
        assert unpack(db.get(Record, videos[3]['id']))['state'] == 'discarded'
        audit = [unpack(r) for r in db.scalars(select(Record).where(Record.kind == 'admin_audit'))]
    assert any(r['action'] == 'feedback_status' for r in audit)
    assert all('合成问题' not in m.canonical(r) for r in audit)
    counts, _ = _validate_state(pilot)
    assert counts['user_feedback'] == 1 and counts['user_feedback_file'] >= 5
    monkeypatch.setattr(f, 'STORAGE_BYTES', 1)
    full = upload(client)
    assert full.status_code == 507 and full.json()['error']['code'] == 'FEEDBACK_STORAGE_FULL'


def test_pagination_and_card_link(pilot):
    """Feedback pages have no overlap and assignment cards include the workbench feedback link."""
    from app import owner_push
    client, _ = pilot.login()
    grant(pilot)
    for i in range(21):
        assert submit(client, text=f'合成问题 {i}').status_code == 201
    first = ok(client.get(F + '/mine'))
    second = ok(client.get(F + '/mine?cursor=' + first['next_cursor']))
    assert len(first['items']) == 20 and len(second['items']) == 1 and second['next_cursor'] is None
    assert not {x['id'] for x in first['items']} & {x['id'] for x in second['items']}
    page = ok(client.get(A))
    assert len(ok(client.get(A + '?cursor=' + page['next_cursor']))['items']) == 1
    event = {'type': 'assignment', 'recipient_role': 'employee', 'task_id': str(uuid4()), 'title': '合成任务', 'task_title': '合成任务'}
    card = owner_push.wire_payload(pilot.cfg, {'agent_id': 123}, event)['msg']['action_card']
    assert card['markdown'].endswith('\n\n[遇到问题？点此反馈](' + pilot.cfg['public_origin'] + '/app/?feedback=1)')
    assert card['single_title'] == '查看任务'


def test_receiving_full_returns_busy(pilot, monkeypatch):
    """Exhausted upload slots return busy without reserving bytes or creating files."""
    import asyncio
    from app import user_feedback as f
    client, _ = pilot.login()
    before = set(f.folder().iterdir())
    monkeypatch.setattr(f, 'RECEIVING', asyncio.Semaphore(0))
    response = upload(client)
    assert response.status_code == 429
    assert response.json()['error']['code'] == 'FEEDBACK_BUSY'
    assert f._reserved == 0 and set(f.folder().iterdir()) == before


def test_inflight_reservation_returns_storage_full(pilot, monkeypatch):
    """An in-flight upload reserves capacity so a second upload fails and reservations are released."""
    import asyncio
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from app import user_feedback as f
    client, _ = pilot.login()
    second, _ = pilot.login()
    # Leave room for one upload but not two, including bytes still being received.
    monkeypatch.setattr(f, 'STORAGE_BYTES', len(MP4) * 2 - 1)
    entered, release = Event(), Event()
    stream_upload = f.attachments.stream_upload

    async def held_stream(*args, **kwargs):
        """Hold the first upload until released so the second request observes its reserved capacity."""
        entered.set()
        assert await asyncio.to_thread(release.wait, 10)
        return await stream_upload(*args, **kwargs)

    monkeypatch.setattr(f.attachments, 'stream_upload', held_stream)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(upload, client, MP4, '片.mp4')
        try:
            assert entered.wait(10)
            assert f._reserved == len(MP4)
            response = upload(second, MP4, '片.mp4')
            assert response.status_code == 507
            assert response.json()['error']['code'] == 'FEEDBACK_STORAGE_FULL'
        finally:
            release.set()
        assert pending.result(timeout=10).status_code == 200
    assert f._reserved == 0 and not f.RECEIVING.locked()


def test_cleanup_retries_discarded_files(pilot):
    """Cleanup removes a discarded file left on disk and remains safe when repeated."""
    from app import user_feedback as f, demo_mvp as m
    from app.models import Session, Record
    from app.service import unpack
    client, _ = pilot.login()
    staged = ok(upload(client))
    with Session() as db:
        row = db.get(Record, staged['id'])
        value = unpack(row)
        path = f.folder() / value['storage_name']
        value['state'] = 'discarded'
        row.data = m.canonical(value)
        db.commit()
    assert path.is_file()
    f.cleanup_feedback()
    assert not path.exists()
    f.cleanup_feedback()


def test_cleanup_removes_old_temporary_files(pilot):
    """Cleanup removes only expired feedback temporary files while retaining recent and unrelated files."""
    import os
    import time
    from app import user_feedback as f
    directory = f.folder()
    old = directory / '.feedback-old'
    converted = directory / '.feedback-old-converted'
    recent = directory / '.feedback-recent'
    unrelated = directory / 'unrelated'
    for path in (old, converted, recent, unrelated):
        path.write_bytes(b'synthetic')
    # Age an unrelated file too, proving cleanup uses the temporary-file naming boundary.
    for path in (old, converted, unrelated):
        os.utime(path, (time.time() - 3601,) * 2)
    f.cleanup_feedback()
    assert not old.exists() and not converted.exists()
    assert recent.is_file() and unrelated.is_file()


def test_missing_file_download_and_detail(pilot):
    """A missing stored file returns a typed 404 and is marked missing in feedback detail."""
    from app import user_feedback as f
    from app.models import Session, Record
    from app.service import unpack
    client, _ = pilot.login()
    grant(pilot)
    staged = ok(upload(client))
    feedback = submit(client, ids=[staged['id']]).json()
    url = A + '/' + feedback['id']
    assert ok(client.get(url))['files'][0]['missing'] is False
    with Session() as db:
        path = f.folder() / unpack(db.get(Record, staged['id']))['storage_name']
    path.unlink()
    response = client.get(url + '/files/' + staged['id'])
    assert response.status_code == 404
    assert response.json()['error']['code'] == 'FEEDBACK_FILE_MISSING'
    assert ok(client.get(url))['files'][0]['missing'] is True
