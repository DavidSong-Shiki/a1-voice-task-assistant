"""Private feedback staging, submission and administrator review.
Workbench routes reuse task attachment validators; admin routes review linked media.
Files remain owner-scoped, and unlinking follows committed expiration."""
from app import platform_fs as pfs
import asyncio
import hashlib
import logging
import os
from pathlib import Path
import re
import tempfile
import time
import unicodedata
from urllib.parse import quote, unquote

from fastapi import Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import select, text
from starlette.concurrency import run_in_threadpool

from app import demo_mvp as m, task_attachments as attachments
from app.models import Record, Session, now
from app.personal_policy import authorization_commit
from app.service import unpack
from app.task_events import context

KIND = 'user_feedback'
FILE_KIND = 'user_feedback_file'
VIDEO_BYTES = 100 * attachments.MIB
STORAGE_BYTES = 5 * 1024**3
RECEIVING = asyncio.Semaphore(3)
_reserved = 0
VIDEOS = {'mp4': 'video/mp4', 'mov': 'video/quicktime',
          'm4v': 'video/x-m4v', 'webm': 'video/webm'}


def capabilities():
    """Return feedback limits and extensions supported by available photo decoders."""
    photos = attachments.PHOTOS.keys()
    if not attachments.heic_decoder_available():
        photos = photos - attachments.HEIF_EXTENSIONS
    return {'max_files': 9, 'max_videos': 3, 'max_total_bytes': 300 * attachments.MIB,
            'photo_bytes': 20 * attachments.MIB, 'document_bytes': 20 * attachments.MIB,
            'video_bytes': VIDEO_BYTES, 'text_max': 2000,
            'extensions': {'photo': sorted(photos), 'video': sorted(VIDEOS),
                           'document': sorted(attachments.DOCUMENTS)}}


def folder():
    """Return the private feedback directory, rejecting symlinks and unsafe permissions."""
    path = m.settings.state_dir / 'feedback'
    path.mkdir(mode=0o700, exist_ok=True)
    if path.is_symlink() or not path.is_dir() or not pfs.private_mode(path.stat().st_mode):
        m.fail('FEEDBACK_STORAGE_UNAVAILABLE', 503)
    return path


def records(db, kind):
    """Select organization feedback records in descending creation and ID order."""
    return db.scalars(select(Record).where(Record.organization_id == m.ORG,
                                          Record.kind == kind).order_by(
                                              Record.created_at.desc(), Record.id.desc()))


def scoped(db, identifier, kind):
    """Load feedback only within the current organization and owner scope."""
    row = db.get(Record, identifier)
    if (row is None or row.organization_id != m.ORG or row.kind != kind
            or unpack(row).get('owner_scope_sha256') != context()[2]):
        m.fail('FEEDBACK_NOT_FOUND', 404)
    return row


def file_view(row, full=False):
    """Return public file fields, optionally including media type and staging state."""
    value = unpack(row)
    fields = ('filename', 'kind', 'media_type', 'byte_size', 'state') if full else (
        'filename', 'kind', 'byte_size')
    return {'id': row.id, **{key: value[key] for key in fields}}


def cleanup_feedback(db=None):
    """Commit expiration before unlinking, retaining discarded rows for retries."""
    if db is None:
        with Session() as session:
            session.execute(text('BEGIN IMMEDIATE'))
            removed = cleanup_feedback(session)
            with authorization_commit(m.settings.state_dir):
                session.commit()
        directory = folder()
        for name in removed:
            (directory / name).unlink(missing_ok=True)
        return
    current = time.time()
    removed = []
    for row in records(db, FILE_KIND):
        value = unpack(row)
        if value['state'] == 'staged' and value['expires_at'] <= current:
            value['state'] = 'discarded'
            m._cas(db, row, row.version, value)
        if value['state'] == 'discarded':
            removed.append(value['storage_name'])
    for path in folder().iterdir():
        if path.name.startswith('.feedback-') and path.is_file() and path.stat().st_mtime < current - 3600:
            removed.append(path.name)
    return removed


async def feedback_sweep():
    """Expire staging periodically and log cleanup failures for the next cycle."""
    from sqlalchemy.exc import OperationalError
    while True:
        try:
            await run_in_threadpool(cleanup_feedback)
        except (OperationalError, OSError):
            logging.getLogger(__name__).exception('Feedback cleanup failed; retrying next sweep')
        await asyncio.sleep(300)


def register(app, auth):
    """Register authenticated staging, submission and personal feedback history routes."""
    if not hasattr(app.state, 'attachment_processing'):
        app.state.attachment_processing = asyncio.Semaphore(2)
    processing = app.state.attachment_processing
    prefix = '/api/v1/feedback'

    @app.middleware('http')
    async def private_responses(req, call_next):
        """Prevent caching of feedback responses, including private administrator file reads."""
        response = await call_next(req)
        if req.url.path == prefix or req.url.path.startswith(prefix + '/') or req.url.path.startswith('/api/v1/admin/feedback'):
            response.headers['Cache-Control'] = ('private, no-store' if '/files/' in req.url.path
                                                  and '/admin/' in req.url.path else 'no-store')
        return response

    @app.get(prefix + '/capabilities')
    def config(user=Depends(auth)):
        """Return feedback upload capabilities to an authenticated actor."""
        return capabilities()

    @app.put(prefix + '/files/{file_id}')
    async def upload(file_id: str, req: Request, user=Depends(auth), db=Depends(m.dbdep)):
        """Reserve capacity and stage validated media with matching retry support."""
        global _reserved
        if not re.fullmatch(attachments.UUID, file_id):
            m.fail('FEEDBACK_FILE_INVALID', 400)
        db.rollback()
        db.execute(text('BEGIN IMMEDIATE'))
        removed = cleanup_feedback(db)
        with authorization_commit(m.settings.state_dir):
            db.info['employee_commit_guard']()
            db.commit()
        directory = folder()
        for name in removed:
            (directory / name).unlink(missing_ok=True)
        try:
            label = unicodedata.normalize('NFC', unquote(req.headers.get('X-A1-Filename', ''), errors='strict')).strip()
        except UnicodeError:
            m.fail('FEEDBACK_FILE_INVALID', 400)
        if (not label or len(label.encode()) > 240 or label.startswith('.') or any(
                c in '/\\:' or unicodedata.category(c).startswith('C') for c in label)):
            m.fail('FEEDBACK_FILE_INVALID', 400)
        extension = Path(label).suffix.lower().lstrip('.')
        if extension not in attachments.PHOTOS and extension not in attachments.DOCUMENTS and extension not in VIDEOS:
            m.fail('FEEDBACK_FILE_TYPE_UNSUPPORTED', 415)
        if extension in attachments.HEIF_EXTENSIONS and not attachments.heic_decoder_available():
            m.fail('FEEDBACK_HEIC_UNSUPPORTED', 415)
        kind = 'video' if extension in VIDEOS else 'photo' if extension in attachments.PHOTOS else 'document'
        limits = capabilities()
        length = req.headers.get('content-length')
        maximum = limits[kind + '_bytes']
        if length is not None:
            if not length.isascii() or not length.isdecimal() or len(length) > 10:
                m.fail('FEEDBACK_FILE_INVALID', 400)
            if int(length) > maximum:
                m.fail('FEEDBACK_FILE_TOO_LARGE', 413)
        reservation = int(length) if length is not None else maximum
        if RECEIVING.locked():
            m.fail('FEEDBACK_BUSY', 429)
        used = sum(unpack(row)['byte_size'] for row in records(db, FILE_KIND)
                   if unpack(row)['state'] in ('staged', 'linked'))
        if used + _reserved + reservation > STORAGE_BYTES:
            m.fail('FEEDBACK_STORAGE_FULL', 507)
        db.rollback()
        # No yield between the capacity check and reservation; acquire is immediate.
        await RECEIVING.acquire()
        _reserved += reservation
        original = converted = target = None
        committed = False
        try:
            fd, name = tempfile.mkstemp(prefix='.feedback-', dir=directory)
            os.close(fd)
            original = Path(name)
            converted = original.with_name(original.name + '-converted')
            try:
                size, original_sha = await attachments.stream_upload(req, original, limits[kind + '_bytes'], timeout=600)
                async with processing:
                    if kind == 'photo':
                        converted.touch(mode=0o600, exist_ok=False)
                        await run_in_threadpool(attachments.convert_photo, original, converted, extension, attachments.capabilities())
                    elif kind == 'document':
                        await run_in_threadpool(attachments.check_document, original, extension)
                    else:
                        with original.open('rb') as stream:
                            magic = stream.read(12)
                        if not (magic.startswith(b'\x1a\x45\xdf\xa3') if extension == 'webm' else magic[4:8] == b'ftyp'):
                            m.fail('FEEDBACK_FILE_TYPE_UNSUPPORTED', 415)
            except HTTPException as error:
                codes = {'ATTACHMENT_TOO_LARGE': 'FEEDBACK_FILE_TOO_LARGE',
                         'ATTACHMENT_FORMAT_INVALID': 'FEEDBACK_FILE_INVALID',
                         'ATTACHMENT_UPLOAD_TIMEOUT': 'FEEDBACK_UPLOAD_TIMEOUT'}
                code = codes.get(error.detail, str(error.detail).replace('ATTACHMENT_', 'FEEDBACK_'))
                m.fail(code, 400 if error.status_code == 422 else error.status_code)
            stored = converted if kind == 'photo' else original
            sha = await run_in_threadpool(attachments.digest, stored)
            db.rollback()
            db.execute(text('BEGIN IMMEDIATE'))
            db.info['employee_commit_guard']()
            # Validate retries after reacquiring the write lock; another upload may have committed.
            existing = db.get(Record, file_id)
            if existing:
                row = scoped(db, file_id, FILE_KIND)
                value = unpack(row)
                if value['uploaded_by']['id'] != user['id']:
                    m.fail('FEEDBACK_NOT_FOUND', 404)
                if (value['state'] == 'discarded' or value['state'] == 'staged' and value['expires_at'] <= time.time()
                        or value['original_sha256'] != original_sha or value['filename'] != label):
                    m.fail('FEEDBACK_FILE_CONFLICT', 409)
                return file_view(row, True)
            used = sum(unpack(row)['byte_size'] for row in records(db, FILE_KIND)
                       if unpack(row)['state'] in ('staged', 'linked'))
            if used + stored.stat().st_size > STORAGE_BYTES:
                m.fail('FEEDBACK_STORAGE_FULL', 507)
            storage_name = f'{file_id}-{sha}.feedback'
            target = directory / storage_name
            pfs.fsync_file(stored)
            os.link(stored, target)
            pfs.fsync_dir(directory)
            value = {'organization_id': context()[0]['organization_id'], 'owner_scope_sha256': context()[2],
                     'state': 'staged', 'feedback_id': None, 'storage_name': storage_name,
                     'filename': label, 'kind': kind, 'media_type': 'image/jpeg' if kind == 'photo' else
                     VIDEOS[extension] if kind == 'video' else attachments.DOCUMENTS[extension],
                     'byte_size': stored.stat().st_size, 'sha256': sha, 'original_sha256': original_sha,
                     'uploaded_by': attachments.uploader(user), 'uploaded_at': now(), 'expires_at': time.time() + 86400}
            row = Record(id=file_id, organization_id=m.ORG, kind=FILE_KIND, data=m.canonical(value), version=1, created_at=now())
            db.add(row)
            with authorization_commit(m.settings.state_dir):
                db.info['employee_commit_guard']()
                db.commit()
            committed = True
            return file_view(row, True)
        finally:
            try:
                if original is not None:
                    original.unlink(missing_ok=True)
                if converted is not None:
                    converted.unlink(missing_ok=True)
                if target is not None and not committed:
                    target.unlink(missing_ok=True)
            finally:
                # Release capacity even when temporary-file cleanup itself fails.
                _reserved -= reservation
                RECEIVING.release()

    @app.delete(prefix + '/files/{file_id}')
    def remove(file_id: str, user=Depends(auth), db=Depends(m.dbdep)):
        """Discard an actor-owned staged file and unlink it after guarded commit."""
        db.execute(text('BEGIN IMMEDIATE'))
        row = scoped(db, file_id, FILE_KIND)
        value = unpack(row)
        if value['uploaded_by']['id'] != user['id']:
            m.fail('FEEDBACK_NOT_FOUND', 404)
        if value['state'] != 'staged':
            m.fail('FEEDBACK_FILE_CONFLICT', 409)
        value['state'] = 'discarded'
        m._cas(db, row, row.version, value)
        with authorization_commit(m.settings.state_dir):
            db.info['employee_commit_guard']()
            db.commit()
        (folder() / value['storage_name']).unlink(missing_ok=True)
        return {'id': file_id, 'state': 'discarded'}

    @app.post(prefix)
    def submit(body: dict, user=Depends(auth), db=Depends(m.dbdep)):
        """Persist an idempotent submission and atomically link its staged files."""
        key, content, ids = body.get('idempotency_key'), body.get('text', ''), body.get('file_ids', [])
        supplied_context = body.get('context', {})
        if (not isinstance(key, str) or not 8 <= len(key) <= 80 or not isinstance(content, str)
                or not isinstance(ids, list) or any(not isinstance(i, str) for i in ids)
                or len(ids) > 9 or len(set(ids)) != len(ids) or not isinstance(supplied_context, dict)):
            m.fail('FEEDBACK_FILE_INVALID', 400)
        content = content.strip()
        if len(content) > 2000:
            m.fail('FEEDBACK_FILE_INVALID', 400)
        if not content and not ids:
            m.fail('FEEDBACK_EMPTY', 400)
        ctx = {}
        for field, maximum in (('page', 200), ('user_agent', 300), ('app_version', 40)):
            value = supplied_context.get(field, '')
            if not isinstance(value, str) or len(value) > maximum:
                m.fail('FEEDBACK_FILE_INVALID', 400)
            ctx[field] = value
        # Bind retries to both content and context within this actor and owner scope.
        signature = hashlib.sha256(m.canonical([content, ids, ctx]).encode()).hexdigest()
        dedup = hashlib.sha256(m.canonical([context()[2], user['id'], key]).encode()).hexdigest()
        db.execute(text('BEGIN IMMEDIATE'))
        prior = db.scalar(select(Record).where(Record.organization_id == m.ORG, Record.kind == KIND, Record.dedup == dedup))
        if prior:
            value = unpack(prior)
            if value['signature'] != signature:
                m.fail('IDEMPOTENCY_CONFLICT', 409)
            db.info['employee_commit_guard']()
            return JSONResponse(value['response'], status_code=201)
        files = [scoped(db, identifier, FILE_KIND) for identifier in ids]
        values = [unpack(row) for row in files]
        if any(v['uploaded_by']['id'] != user['id'] or v['state'] != 'staged'
               or v['expires_at'] <= time.time() for v in values):
            m.fail('FEEDBACK_FILE_INVALID', 400)
        if sum(v['kind'] == 'video' for v in values) > 3 or sum(v['byte_size'] for v in values) > capabilities()['max_total_bytes']:
            m.fail('FEEDBACK_FILE_INVALID', 400)
        value = {'organization_id': context()[0]['organization_id'], 'owner_scope_sha256': context()[2],
                 'text': content, 'files': ids, 'submitted_by': attachments.uploader(user), 'submitted_at': now(),
                 'context': ctx, 'status': 'open', 'admin_note': None, 'handled_by': None, 'handled_at': None,
                 'idempotency_key': key, 'signature': signature}
        row = Record(organization_id=m.ORG, kind=KIND, dedup=dedup, data=m.canonical(value), version=1, created_at=now())
        db.add(row)
        db.flush()
        result = {'id': row.id, 'status': 'open', 'submitted_at': value['submitted_at'], 'files': [file_view(f) for f in files]}
        value['response'] = result
        row.data = m.canonical(value)
        # File links and the cached idempotent response belong to the same commit.
        for file, data in zip(files, values):
            data.update(state='linked', feedback_id=row.id)
            m._cas(db, file, file.version, data)
        with authorization_commit(m.settings.state_dir):
            db.info['employee_commit_guard']()
            db.commit()
        return JSONResponse(result, status_code=201)

    @app.get(prefix + '/mine')
    def mine(cursor: str = '', user=Depends(auth), db=Depends(m.dbdep)):
        """Return a scoped page of the current actor feedback with file summaries."""
        rows = [r for r in records(db, KIND) if (v := unpack(r))['submitted_by']['id'] == user['id']
                and v['owner_scope_sha256'] == context()[2]]
        page, following = page_rows(rows, cursor)
        items = []
        for row in page:
            value = unpack(row)
            items.append({'id': row.id, **{k: value[k] for k in ('text', 'status', 'submitted_at', 'handled_at', 'admin_note')},
                          'files': [file_view(scoped(db, i, FILE_KIND)) for i in value['files']]})
        db.info['employee_commit_guard']()
        return {'items': items, 'next_cursor': following}


def page_rows(rows, cursor):
    """Return up to twenty rows after a known cursor and the next cursor when needed."""
    if cursor:
        index = next((i for i, row in enumerate(rows) if row.id == cursor), None)
        if index is None:
            m.fail('FEEDBACK_CURSOR_INVALID', 400)
        rows = rows[index + 1:]
    return rows[:20], rows[19].id if len(rows) > 20 else None


def detail(db, row):
    """Build administrator feedback details including attachment availability."""
    value = unpack(row)
    files = []
    for identifier in value['files']:
        file = scoped(db, identifier, FILE_KIND)
        item = file_view(file, True)
        item.pop('state')
        item['missing'] = not (folder() / unpack(file)['storage_name']).is_file()
        files.append(item)
    return {'id': row.id, 'version': row.version,
            **{key: value[key] for key in ('text', 'submitted_by', 'submitted_at', 'context', 'status',
                                          'admin_note', 'handled_by', 'handled_at')}, 'files': files}


def register_admin(app, auth):
    """Register review and file routes protected by administrator authentication."""
    prefix = '/api/v1/admin/feedback'

    @app.get(prefix + '/summary')
    def summary(user=Depends(auth), db=Depends(m.dbdep)):
        """Count open feedback records within the current owner scope."""
        return {'open_count': sum(unpack(r)['status'] == 'open' for r in records(db, KIND)
                                  if unpack(r)['owner_scope_sha256'] == context()[2])}

    @app.get(prefix)
    def listing(status: str = 'open', q: str = '', cursor: str = '', user=Depends(auth), db=Depends(m.dbdep)):
        """Return a filtered review page with attachment counts and the open total."""
        if status not in ('open', 'resolved', 'all'):
            m.fail('FEEDBACK_STATUS_INVALID', 400)
        rows = [r for r in records(db, KIND) if unpack(r)['owner_scope_sha256'] == context()[2]]
        count = sum(unpack(r)['status'] == 'open' for r in rows)
        rows = [r for r in rows if (status == 'all' or unpack(r)['status'] == status)
                and (not q or q.casefold() in unpack(r)['text'].casefold() or q.casefold() in unpack(r)['submitted_by']['name'].casefold())]
        page, following = page_rows(rows, cursor)
        items = []
        for row in page:
            value = unpack(row)
            counts = dict.fromkeys(('photo', 'video', 'document'), 0)
            for i in value['files']:
                counts[unpack(scoped(db, i, FILE_KIND))['kind']] += 1
            items.append({'id': row.id, 'version': row.version, 'text_preview': value['text'][:80],
                          'submitted_by': {k: value['submitted_by'][k] for k in ('name', 'role')},
                          'submitted_at': value['submitted_at'], 'status': value['status'], 'file_counts': counts})
        return {'items': items, 'next_cursor': following, 'open_count': count}

    @app.get(prefix + '/{identifier}')
    def get_detail(identifier: str, user=Depends(auth), db=Depends(m.dbdep)):
        """Return feedback after organization and owner-scope validation."""
        return detail(db, scoped(db, identifier, KIND))

    @app.get(prefix + '/{identifier}/files/{file_id}')
    def download(identifier: str, file_id: str, user=Depends(auth), db=Depends(m.dbdep)):
        """Serve a file only when linked to the requested scoped feedback record."""
        feedback = unpack(scoped(db, identifier, KIND))
        row = scoped(db, file_id, FILE_KIND)
        value = unpack(row)
        if file_id not in feedback['files'] or value['state'] != 'linked' or value['feedback_id'] != identifier:
            m.fail('FEEDBACK_NOT_FOUND', 404)
        name = value['storage_name']
        if not re.fullmatch(attachments.UUID + r'-[a-f0-9]{64}\.feedback', name):
            m.fail('FEEDBACK_NOT_FOUND', 404)
        path = folder() / name
        if path.is_symlink():
            m.fail('FEEDBACK_NOT_FOUND', 404)
        if not path.is_file():
            m.fail('FEEDBACK_FILE_MISSING', 404)
        return FileResponse(path, media_type=value['media_type'], headers={
            'Content-Disposition': "inline; filename*=UTF-8''" + quote(value['filename'], safe=''),
            'X-Content-Type-Options': 'nosniff', 'Cache-Control': 'private, no-store'})

    @app.post(prefix + '/{identifier}/status')
    def change_status(identifier: str, body: dict, user=Depends(auth), db=Depends(m.dbdep)):
        """Update review status at the expected version and audit the administrator action."""
        status, note = body.get('status'), body.get('note')
        if status not in ('open', 'resolved') or note is not None and (not isinstance(note, str) or len(note) > 500):
            m.fail('FEEDBACK_STATUS_INVALID', 400)
        db.execute(text('BEGIN IMMEDIATE'))
        row = scoped(db, identifier, KIND)
        if type(body.get('version')) is not int or body['version'] != row.version:
            m.fail('VERSION_CONFLICT', 409)
        value = unpack(row)
        value.update(status=status, admin_note=note, handled_by=m.actor(user), handled_at=now())
        m._cas(db, row, row.version, value)
        from app import admin_center
        admin_center._audit(db, user, 'feedback_status', '更新问题反馈状态', identifier, {'status': status})
        db.commit()
        return detail(db, row)
