"""Private, task-scoped staged files and atomic event attachment binding.
Role APIs register these routes; task events link validated staging records.
Uploads remain private; linking requires unexpired staging in the event transaction."""
from app import platform_fs as pfs
import asyncio
from functools import lru_cache
import hashlib
import os
from pathlib import Path
import re
import stat
import tempfile
import time
import unicodedata
from urllib.parse import quote, unquote
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from fastapi import Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select, text
from starlette.concurrency import run_in_threadpool

from app import demo_mvp as m
from app.models import Record, Session, now
from app.service import unpack

UUID = r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}'
ROUTE = rf'/api/v1/(leader|employee)/tasks/{UUID}/attachments/{UUID}'
MIB = 1024 * 1024
DOCUMENTS = {
    'pdf': 'application/pdf', 'doc': 'application/msword',
    'xls': 'application/vnd.ms-excel', 'ppt': 'application/vnd.ms-powerpoint',
    'docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    'xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    'pptx': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
    'txt': 'text/plain', 'csv': 'text/csv',
}
HEIF_EXTENSIONS = {'heic','heif'}
PHOTOS = {'jpg':'JPEG','jpeg':'JPEG','png':'PNG','webp':'WEBP','heic':'HEIF','heif':'HEIF'}
PACKAGE_ENTRY = {'docx':'word/document.xml','xlsx':'xl/workbook.xml','pptx':'ppt/presentation.xml'}
OLE_ENTRY = {'doc':'WordDocument','xls':'Workbook','ppt':'PowerPoint Document'}
KIND = 'task_attachment'
FILE = re.compile(rf'{UUID}-[a-f0-9]{{64}}\.attachment')


def cap_value(name, default, maximum):
    """Read an attachment limit from the environment and enforce its allowed range."""
    value = int(os.getenv('TASK_ATTACHMENT_' + name, str(default)))
    if not 1 <= value <= maximum:
        raise ValueError('ATTACHMENT_CONFIG_INVALID')
    return value


@lru_cache(maxsize=1)
def heic_decoder_available():
    """Register the HEIF opener once and report whether an HEVC decoder is available."""
    try:
        from pillow_heif import libheif_info, register_heif_opener
        if not any('HEVC' in description.upper() for description in libheif_info()['decoders'].values()):
            return False
        register_heif_opener(thumbnails=False,depth_images=False,aux_images=False,decode_threads=2)
    except (ImportError,OSError,RuntimeError):
        return False
    return True


def capabilities():
    """Return upload limits and extensions supported by the installed decoders."""
    heic=heic_decoder_available()
    photos=PHOTOS.keys() if heic else PHOTOS.keys()-HEIF_EXTENSIONS
    return {
        'enabled':True,
        'max_document_bytes':cap_value('DOCUMENT_BYTES',20*MIB,20*MIB),
        'max_photo_input_bytes':cap_value('PHOTO_INPUT_BYTES',20*MIB,20*MIB),
        'max_files':cap_value('FILES',9,9),
        'max_total_input_bytes':cap_value('TOTAL_INPUT_BYTES',50*MIB,50*MIB),
        'max_photo_output_bytes':cap_value('PHOTO_OUTPUT_BYTES',2*MIB,2*MIB),
        'max_photo_edge':cap_value('PHOTO_EDGE',2048,2048),
        'max_photo_pixels':cap_value('PHOTO_PIXELS',40_000_000,40_000_000),
        'allowed_extensions':sorted(DOCUMENTS.keys()|photos),
        'heic_supported':heic,
        'staging_ttl_seconds':cap_value('TTL_SECONDS',86400,86400),
    }


def filename(header):
    """Validate a decoded display filename and return its supported extension."""
    try:
        value = unicodedata.normalize('NFC',unquote(header,errors='strict')).strip()
    except UnicodeError:
        m.fail('ATTACHMENT_FILENAME_INVALID')
    if not value or len(value.encode())>240 or value.startswith('.') or any(
        c in '/\\:' or unicodedata.category(c).startswith('C') for c in value
    ):
        m.fail('ATTACHMENT_FILENAME_INVALID')
    extension = Path(value).suffix.lower().lstrip('.')
    if extension in HEIF_EXTENSIONS and not heic_decoder_available():
        m.fail('ATTACHMENT_HEIC_UNSUPPORTED',415)
    if extension not in DOCUMENTS and extension not in PHOTOS:
        m.fail('ATTACHMENT_TYPE_UNSUPPORTED',415)
    return value,extension


def media():
    """Return the private media directory, rejecting symlinks and unsafe permissions."""
    folder = m.settings.state_dir/'media'
    folder.mkdir(mode=0o700,exist_ok=True)
    if folder.is_symlink() or not folder.is_dir() or not pfs.private_mode(folder.stat().st_mode):
        m.fail('ATTACHMENT_STORAGE_UNAVAILABLE',503)
    return folder


def digest(path):
    """Return the SHA-256 digest of a file without loading it all into memory."""
    with path.open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def check_document(path,extension):
    """Reject document contents that do not match the supported format checks."""
    with path.open('rb') as stream:
        first=stream.read(16)
        if extension=='pdf':
            stream.seek(max(0,path.stat().st_size-2048))
            last=re.search(rb'startxref\s+([0-9]{1,10})\s+%%EOF\s*$',stream.read())
            valid=False
            if last and re.match(rb'%PDF-[12]\.\d',first) and int(last[1])<path.stat().st_size:
                stream.seek(int(last[1]))
                xref=stream.read(4096)
                valid=bool(re.match(rb'xref\s',xref) or re.match(rb'\d+\s+\d+\s+obj\b',xref)
                           and re.search(rb'/Type\s*/XRef\b',xref))
        # Inspect package structure and bounded XML rather than trusting the suffix.
        elif extension in PACKAGE_ENTRY:
            try:
                with ZipFile(path) as package:
                    names=package.namelist()
                    valid=(len(names)<=4096 and len(names)==len(set(names))
                           and PACKAGE_ENTRY[extension] in names and '[Content_Types].xml' in names
                           and not any(n.endswith('/vbaProject.bin') for n in names))
                    if valid:
                        with package.open('[Content_Types].xml') as types:
                            data=types.read(131073)
                        media_type=DOCUMENTS[extension]+'.main+xml'
                        valid=len(data)<=131072 and b'<!DOCTYPE' not in data.upper()
                        if valid:
                            ns='{http://schemas.openxmlformats.org/package/2006/content-types}'
                            types=ElementTree.fromstring(data)
                            valid=types.tag==ns+'Types' and any(
                                node.get('PartName')=='/'+PACKAGE_ENTRY[extension]
                                and node.get('ContentType')==media_type for node in types.findall(ns+'Override'))
            except (BadZipFile,OSError,RuntimeError,NotImplementedError,ElementTree.ParseError):
                valid=False
        elif extension in OLE_ENTRY:
            import olefile
            try:
                with olefile.OleFileIO(path) as document:
                    valid=document.exists(OLE_ENTRY[extension]) or extension=='xls' and document.exists('Book')
            except (OSError,ValueError):
                valid=False
        else:
            import codecs
            stream.seek(0)
            decoder=codecs.getincrementaldecoder('utf-8-sig')()
            valid=True
            try:
                for chunk in iter(lambda:stream.read(65536),b''):
                    if any(ord(c)<32 and c not in '\n\r\t' for c in decoder.decode(chunk)):
                        valid=False
                        break
                decoder.decode(b'',final=True)
            except UnicodeError:
                valid=False
    if not valid:
        m.fail('ATTACHMENT_FORMAT_INVALID')


def check_heif_boxes(source):
    # A still-image decoder can expose the cover of a container with a movie
    # track. Refuse such files instead of silently dropping the track.
    """Reject malformed HEIF containers and containers carrying movie tracks."""
    with source.open('rb') as stream:
        total=os.fstat(stream.fileno()).st_size
        for _ in range(4096):
            start=stream.tell()
            if start==total:
                return
            header=stream.read(8)
            if len(header)!=8 or header[4:] in (b'moov',b'moof'):
                break
            size=int.from_bytes(header[:4],'big')
            if size==1:
                size=int.from_bytes(stream.read(8),'big')
                if size<16:
                    break
            elif size==0:
                size=total-start
            if size<8 or start+size>total:
                break
            stream.seek(start+size)
    m.fail('ATTACHMENT_FORMAT_INVALID')


def convert_photo(source,target,extension,limits):
    """Validate a single still image and write a bounded JPEG without source metadata."""
    from PIL import Image,ImageOps,UnidentifiedImageError
    heif=extension in HEIF_EXTENSIONS
    try:
        if heif:
            if not heic_decoder_available():
                m.fail('ATTACHMENT_HEIC_UNSUPPORTED',415)
            check_heif_boxes(source)
        with Image.open(source,formats=[PHOTOS[extension]]) as original:
            if heif and original.custom_mimetype not in ('image/heic','image/heif'):
                m.fail('ATTACHMENT_FORMAT_INVALID')
            if original.width*original.height>limits['max_photo_pixels']:
                m.fail('ATTACHMENT_IMAGE_LIMIT')
            if getattr(original,'n_frames',1)!=1:
                m.fail('ATTACHMENT_FORMAT_INVALID')
            original.load()
            if original.width*original.height>limits['max_photo_pixels']:
                m.fail('ATTACHMENT_IMAGE_LIMIT')
            # The HEIF plugin applies item transformations and normalizes
            # orientation metadata. Do not apply EXIF rotation a second time.
            picture=original if heif else ImageOps.exif_transpose(original)
            picture.thumbnail((limits['max_photo_edge'],)*2,Image.Resampling.LANCZOS)
            # A new image discards EXIF, ICC and other source metadata.
            pixels=picture.convert('RGBA')
            clean=Image.new('RGB',pixels.size,'white')
            clean.paste(pixels,mask=pixels.getchannel('A'))
    except Image.DecompressionBombError:
        m.fail('ATTACHMENT_IMAGE_LIMIT')
    except (UnidentifiedImageError,OSError,ValueError,SyntaxError,RuntimeError,EOFError):
        m.fail('ATTACHMENT_FORMAT_INVALID')
    try:
        for quality in (88,78,66,52,38):
            clean.save(target,format='JPEG',quality=quality,optimize=True)
            if 0<target.stat().st_size<=limits['max_photo_output_bytes']:
                return
    except (OSError,ValueError):
        m.fail('ATTACHMENT_IMAGE_COMPRESSION_FAILED')
    m.fail('ATTACHMENT_IMAGE_COMPRESSION_FAILED')


def records(db,task_id=None,state=None):
    """Select organization attachment records with optional task and state filters."""
    query=select(Record).where(Record.organization_id==m.ORG,Record.kind==KIND)
    if task_id is not None:
        query=query.where(func.json_extract(Record.data,'$.task_id')==task_id)
    if state is not None:
        query=query.where(func.json_extract(Record.data,'$.state')==state)
    return db.scalars(query.order_by(Record.created_at,Record.id))


def public(row,role):
    """Return attachment metadata and a role-specific URL without storage paths."""
    value=unpack(row)
    fields=('filename','media_type','byte_size','original_byte_size','sha256','kind',
            'uploaded_at','uploaded_by','attached_at','event_id','event_type')
    return {'id':row.id,**{k:value.get(k) for k in fields},
            'download_url':f'/api/v1/{role}/tasks/{value["task_id"]}/attachments/{row.id}'}


def task_detail(db,task_id,user):
    """Return scoped linked attachments grouped by their persisted task events."""
    from app.task_events import context
    scope=context()[2]
    rows=[row for row in records(db,task_id,'linked') if unpack(row)['owner_scope_sha256']==scope]
    if rows:
        scoped_task(db,task_id,user)
    values=[public(row,user['role']) for row in rows]
    events=[]
    for event_id in dict.fromkeys(v['event_id'] for v in values):
        event=db.get(Record,event_id)
        if event is None or event.kind!='mvp_notice':
            m.fail('ATTACHMENT_EVENT_UNAVAILABLE',503)
        metadata=unpack(event)
        events.append({'event_id':event_id,'event_type':metadata['type'],'occurred_at':metadata['occurred_at'],
                       'text':metadata.get('message') if metadata['type']=='supplemental_instruction' else None,
                       'attachment_ids':[v['id'] for v in values if v['event_id']==event_id]})
    return {'attachments':values,'attachment_events':events}


def uploader(user):
    """Capture the uploader identity and role used by later ownership checks."""
    return {**m.actor(user),'role':user['role']}


def scoped_task(db,identifier,user):
    """Load a task or request only when the current actor and directory permit access."""
    candidate=db.get(Record,identifier)
    if user['role']=='member':
        if candidate is None or candidate.organization_id!=m.ORG or candidate.kind not in ('task','task_request'):
            m.fail('NOT_FOUND',404)
        value=unpack(candidate)
        if (value.get('source_kind')!=m.SOURCE
                or value.get('acceptance_run_id')
                or (value.get('created_by',{}).get('id')!=user['id']
                    and value.get('assignee',{}).get('id')!=user['id'])):
            m.fail('NOT_FOUND',404)
        return candidate
    if candidate is not None and candidate.kind=='task_request':
        row=m._get(db,identifier,'task_request',user,creator_only=user['role']=='leader')
        value=unpack(row)
        if value.get('source_kind')!=m.SOURCE or value.get('acceptance_run_id'):m.fail('NOT_FOUND',404)
        if user['role']=='employee':
            from app.employee_api import owned
            if not owned(value,user):m.fail('NOT_FOUND',404)
            from app.enterprise_directory import assignment_member
            from app.directory_provider import DirectoryError
            try:person=assignment_member(db,user['id'])
            except DirectoryError:m.fail('NOT_FOUND',404)
            if person['identity_evidence']!='dingtalk_readonly':m.fail('NOT_FOUND',404)
        return row
    if user['role']=='leader':
        from app.leader_task_messages import visible_task
        return visible_task(db,identifier,user)[0]
    from app.employee_api import task
    from app.enterprise_directory import assignment_member
    from app.directory_provider import DirectoryError
    row=task(db,identifier,user)
    try:
        person=assignment_member(db,user['id'])
    except DirectoryError:
        m.fail('NOT_FOUND',404)
    if person['identity_evidence']!='dingtalk_readonly':
        m.fail('NOT_FOUND',404)
    return row


def attachment(db,task_id,identifier):
    """Load an attachment only within the current organization, task and owner scope."""
    from app.task_events import context
    row=db.get(Record,identifier)
    if (not row or row.organization_id!=m.ORG or row.kind!=KIND
            or unpack(row).get('task_id')!=task_id or unpack(row).get('owner_scope_sha256')!=context()[2]):
        m.fail('ATTACHMENT_NOT_FOUND',404)
    return row


def same_uploader(value,user):
    """Check both actor ID and role against the original uploader."""
    actor=value['uploaded_by']
    return actor['id']==user['id'] and actor['role']==user['role']


def limit_group(values,limits):
    """Enforce the file count and combined original-byte limit for a group."""
    if len(values)>limits['max_files']:
        m.fail('ATTACHMENT_COUNT_LIMIT')
    if sum(v['original_byte_size'] for v in values)>limits['max_total_input_bytes']:
        m.fail('ATTACHMENT_TOTAL_LIMIT',413)


def link(db,task_id,event,user,identifiers):
    """Bind unexpired staged uploads to an event within the caller transaction."""
    if not identifiers:
        return
    if m.settings.mode!='personal_pilot':
        m.fail('FEATURE_DISABLED',403)
    scoped_task(db,task_id,user)
    if len(set(identifiers))!=len(identifiers):
        m.fail('ATTACHMENT_IDS_INVALID')
    rows=[attachment(db,task_id,key) for key in identifiers]
    values=[unpack(row) for row in rows]
    limit_group(values,capabilities())
    # Linking is one-way and must share the event transaction to avoid partial binding.
    for row,value in zip(rows,values):
        if not same_uploader(value,user):
            m.fail('ATTACHMENT_NOT_FOUND',404)
        if value['state']=='linked':
            m.fail('ATTACHMENT_ALREADY_LINKED',409)
        if value['state']!='staged' or value['expires_at']<=time.time():
            m.fail('ATTACHMENT_NOT_FOUND',404)
        name=value['storage_name']
        if not FILE.fullmatch(name):
            m.fail('ATTACHMENT_STORAGE_UNAVAILABLE',503)
        file=media()/name
        if (not file.is_file() or file.is_symlink() or file.stat().st_size!=value['byte_size']
                or digest(file)!=value['sha256']):
            m.fail('ATTACHMENT_STORAGE_UNAVAILABLE',503)
        value.update(state='linked',event_id=event.id,event_type=unpack(event)['type'],attached_at=now())
        m._cas(db,row,row.version,value)


def discard(db,row,value):
    """Mark a staged upload discarded and return its storage name for later deletion."""
    if value['state']=='discarded':
        return
    if value['state']!='staged':
        m.fail('ATTACHMENT_ALREADY_LINKED',409)
    name=value['storage_name']
    if not FILE.fullmatch(name):
        m.fail('ATTACHMENT_STORAGE_UNAVAILABLE',503)
    m._cas(db,row,row.version,{'state':'discarded','task_id':value['task_id'],
                              'uploaded_by':value['uploaded_by'],'owner_scope_sha256':value['owner_scope_sha256'],
                              'discarded_at':time.time(),
                              'source_kind':m.SOURCE,'synthetic':True})
    return name


def cleanup():
    """Expire staged uploads, remove old orphans and unlink expired files after commit."""
    with Session() as db:
        # Serialize expiration with concurrent staging and event-link writes.
        db.execute(text('BEGIN IMMEDIATE'))
        current=time.time()
        expired=[]
        for row in list(records(db,state='staged')):
            value=unpack(row)
            if value['expires_at']<=current:
                expired.append(discard(db,row,value))
        folder=media()
        known={unpack(row).get('storage_name') for row in records(db)}
        for file in folder.iterdir():
            if (FILE.fullmatch(file.name) or file.name.startswith('.task-attachment-')) and file.name not in known:
                if file.lstat().st_mtime<current-86400:
                    file.unlink(missing_ok=True)
        db.commit()
        for name in expired:
            (folder/name).unlink(missing_ok=True)


async def sweep():
    """Periodically run staging cleanup, retrying storage or database failures next cycle."""
    from sqlalchemy.exc import OperationalError
    while True:
        try:
            await run_in_threadpool(cleanup)
        except (OperationalError,OSError):
            pass
        await asyncio.sleep(300)


async def stream_upload(req,path,maximum,timeout=60):
    """Stream a bounded request to disk and return its byte count and SHA-256 digest."""
    length=req.headers.get('content-length')
    if length is not None:
        if not length.isascii() or not length.isdecimal() or len(length)>10:
            m.fail('ATTACHMENT_FORMAT_INVALID')
        if int(length)>maximum:
            m.fail('ATTACHMENT_TOO_LARGE',413)
    size=0
    checksum=hashlib.sha256()
    try:
        async with asyncio.timeout(timeout):
            with path.open('wb') as file:
                async for chunk in req.stream():
                    size+=len(chunk)
                    if size>maximum:
                        m.fail('ATTACHMENT_TOO_LARGE',413)
                    checksum.update(chunk)
                    file.write(chunk)
    except TimeoutError:
        m.fail('ATTACHMENT_UPLOAD_TIMEOUT',408)
    if not size or length is not None and size!=int(length):
        m.fail('ATTACHMENT_FORMAT_INVALID')
    return size,checksum.hexdigest()


def register(app,role,auth):
    """Register authenticated attachment routes and the shared image-processing limit."""
    prefix=f'/api/v1/{role}'
    path=prefix+'/tasks/{task_id}/attachments/{identifier}'
    if not hasattr(app.state,'attachment_processing'):
        app.state.attachment_processing=asyncio.Semaphore(2)
    processing=app.state.attachment_processing

    @app.get(prefix+'/attachments/capabilities')
    def config(user=Depends(auth)):
        """Return attachment capabilities to an authenticated actor."""
        return capabilities()

    @app.put(path)
    async def upload(task_id:str,identifier:str,req:Request,user=Depends(auth),db=Depends(m.dbdep)):
        """Stage a validated upload, accepting matching retries under the same identifier."""
        m.reject_archived(unpack(scoped_task(db,task_id,user)),user)
        db.rollback()
        label,extension=filename(req.headers.get('X-A1-Filename',''))
        limits=capabilities()
        image=extension in PHOTOS
        folder=media()
        fd,name=tempfile.mkstemp(prefix='.task-attachment-',dir=folder)
        os.close(fd)
        original=Path(name)
        processed=original.with_name(original.name+'-converted')
        try:
            maximum=limits['max_photo_input_bytes' if image else 'max_document_bytes']
            size,original_sha=await stream_upload(req,original,maximum)
            async with processing:
                if image:
                    processed.touch(mode=0o600,exist_ok=False)
                    await run_in_threadpool(convert_photo,original,processed,extension,limits)
                else:
                    await run_in_threadpool(check_document,original,extension)
            stored=processed if image else original
            sha=await run_in_threadpool(digest,stored)
            db.rollback()
            db.execute(text('BEGIN IMMEDIATE'))
            # Recheck authority after the upload and conversion have yielded control.
            db.info['employee_commit_guard']()
            m.reject_archived(unpack(scoped_task(db,task_id,user)),user)
            existing=db.get(Record,identifier)
            # A repeated identifier may reuse identical content, never replace another upload.
            if existing:
                current=unpack(attachment(db,task_id,identifier))
                if not same_uploader(current,user):
                    m.fail('ATTACHMENT_NOT_FOUND',404)
                if (current['state']=='discarded'
                        or current['state']=='staged' and current['expires_at']<=time.time()
                        or current['original_sha256']!=original_sha or current['original_filename']!=label):
                    m.fail('ATTACHMENT_CONFLICT',409)
                return public(existing,role)
            active=[v for row in records(db,task_id,'staged') if same_uploader(v:=unpack(row),user)
                    and v['expires_at']>time.time()]
            limit_group([*active,{'original_byte_size':size}],limits)
            name=f'{identifier}-{sha}.attachment'
            target=folder/name
            pfs.fsync_file(stored)
            try:
                os.link(stored,target)
            except FileExistsError:
                if target.is_symlink() or digest(target)!=sha:
                    m.fail('ATTACHMENT_CONFLICT',409)
            pfs.fsync_dir(folder)
            from app.task_events import context
            value={'task_id':task_id,'state':'staged','storage_name':name,'owner_scope_sha256':context()[2],
                   'filename':Path(label).stem+'.jpg' if image else label,'original_filename':label,
                   'original_sha256':original_sha,'sha256':sha,'original_byte_size':size,
                   'byte_size':stored.stat().st_size,'media_type':'image/jpeg' if image else DOCUMENTS[extension],
                   'kind':'photo' if image else 'document','uploaded_by':uploader(user),
                   'uploaded_at':now(),'expires_at':time.time()+limits['staging_ttl_seconds']}
            row=Record(id=identifier,organization_id=m.ORG,kind=KIND,data=m.canonical({
                'source_kind':m.SOURCE,'synthetic':True,**value}),version=1,created_at=now())
            db.add(row)
            from app.personal_policy import authorization_commit
            result=public(row,role)
            with authorization_commit(m.settings.state_dir):
                db.info['employee_commit_guard']()
                db.commit()
            return result
        finally:
            original.unlink(missing_ok=True)
            processed.unlink(missing_ok=True)

    @app.delete(path)
    def remove(task_id:str,identifier:str,user=Depends(auth),db=Depends(m.dbdep)):
        """Discard an upload owned by this actor and unlink it after commit."""
        db.execute(text('BEGIN IMMEDIATE'))
        m.reject_archived(unpack(scoped_task(db,task_id,user)),user)
        row=attachment(db,task_id,identifier)
        value=unpack(row)
        if not same_uploader(value,user):
            m.fail('ATTACHMENT_NOT_FOUND',404)
        from app.personal_policy import authorization_commit
        with authorization_commit(m.settings.state_dir):
            db.info['employee_commit_guard']()
            name=discard(db,row,value)
            db.commit()
        if name:
            (media()/name).unlink(missing_ok=True)
        return {'id':identifier,'state':'discarded'}

    @app.get(path)
    def download(task_id:str,identifier:str,user=Depends(auth),db=Depends(m.dbdep)):
        """Stream an authorized attachment after validating the open file and its digest."""
        scoped_task(db,task_id,user)
        row=attachment(db,task_id,identifier)
        value=unpack(row)
        if value['state']!='linked' and not (
            value['state']=='staged' and value['expires_at']>time.time() and same_uploader(value,user)
        ):
            m.fail('ATTACHMENT_NOT_FOUND',404)
        name=value['storage_name']
        if not FILE.fullmatch(name):
            m.fail('ATTACHMENT_STORAGE_UNAVAILABLE',503)
        db.info['employee_commit_guard']()
        try:
            fd=os.open(media()/name,os.O_RDONLY|pfs.NOFOLLOW|pfs.NONBLOCK)
        except OSError:
            m.fail('ATTACHMENT_STORAGE_UNAVAILABLE',503)
        file=os.fdopen(fd,'rb')
        # Validate the opened descriptor so path replacement cannot bypass file checks.
        metadata=os.fstat(fd)
        if (not stat.S_ISREG(metadata.st_mode) or metadata.st_size!=value['byte_size']
                or hashlib.file_digest(file,'sha256').hexdigest()!=value['sha256']):
            file.close()
            m.fail('ATTACHMENT_STORAGE_UNAVAILABLE',503)

        file.seek(0)

        def body():
            """Yield file chunks and close the validated descriptor when iteration ends."""
            with file:
                yield from iter(lambda:file.read(65536),b'')

        return StreamingResponse(body(),media_type='image/jpeg' if value['kind']=='photo' else 'application/octet-stream',headers={
            'Content-Disposition':"attachment; filename*=UTF-8''"+quote(value['filename'],safe=''),
            'Content-Length':str(value['byte_size']),
        })
