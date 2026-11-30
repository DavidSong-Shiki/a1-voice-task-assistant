"""Strict synthetic test-batch manifests and observed DWS v1.0.65 list wire format.
The batch scheduler and discovery worker use these bounds and source checks.
Provider status=10 was observed during transcription and never proves readiness."""
from datetime import datetime, timezone
import hashlib
import re
import time
from zoneinfo import ZoneInfo

from app.bridge_protocol import BridgeError, canonical, load_control, read_private


def number(value):
    """Parse supported Arabic or Chinese numeric text, rejecting unsupported forms."""
    if value.isascii() and value.isdigit():return int(value)
    digits={c:i for i,c in enumerate('零一二三四五六七八九')};digits.update({'〇':0,'两':2})
    if value in digits:return digits[value]
    if value=='十':return 10
    if value.count('十')==1:
        a,b=value.split('十')
        if (not a or a in digits) and (not b or b in digits):return (digits[a] if a else 1)*10+(digits[b] if b else 0)
    raise BridgeError('TEXT_NORMALIZATION_UNSUPPORTED')


def normalize_dates(text):
    """Normalize explicit Chinese year-month-day expressions to ISO calendar dates."""
    pattern=r'([零〇一二三四五六七八九\d]{4})年([一二三四五六七八九十\d]{1,3})月([一二三四五六七八九十\d]{1,3})[日号]'
    def date(match):
        """Convert one matched explicit date, rejecting invalid calendar values."""
        y=''.join(str(number(c)) for c in match[1]);m=number(match[2]);d=number(match[3])
        try:return datetime(int(y),m,d).date().isoformat()
        except ValueError:raise BridgeError('INVALID_EXPLICIT_DATE') from None
    return re.sub(pattern,date,text)


def normalized_hash(text):
    """Hash text after bounded date, clock-number and punctuation normalization."""
    value=normalize_dates(text)
    value=re.sub(r'([零〇一二两三四五六七八九十\d]{1,3})点',lambda m:str(number(m[1]))+'点',value)
    # Do not drop names, negations, action words or arbitrary digits.
    value=re.sub(r'[\s，。！？；、,.!?;：:]', '', value)
    return hashlib.sha256(value.encode()).hexdigest()


def instant(value):
    """Parse a timezone-aware batch timestamp or reject it with a stable error code."""
    try:
        result=datetime.fromisoformat(value)
        if result.tzinfo is None:raise ValueError()
        return result
    except (ValueError,TypeError):raise BridgeError('INVALID_BATCH_TIME') from None


def validate_manifest(value):
    """Validate the exact synthetic target schema, bounds and no-notification policy."""
    keys=set('version synthetic_batch nonce targets min_read_delay'.split())
    if type(value) is not dict or set(value)!=keys or type(value['version']) is not int or value['version']!=1 or value['synthetic_batch'] is not True:
        raise BridgeError('INVALID_BATCH_MANIFEST')
    if type(value['nonce']) is not str or not re.fullmatch('[a-z0-9]{8,24}',value['nonce']):raise BridgeError('INVALID_BATCH_NONCE')
    if type(value['min_read_delay']) is not int or not 30<=value['min_read_delay']<=60:raise BridgeError('INVALID_BATCH_DELAY')
    items=value['targets']
    if type(items) is not list or not 1<=len(items)<=3:raise BridgeError('INVALID_BATCH_TARGETS')
    seen=set()
    for item in items:
        if type(item) is not dict or set(item)!=set('title text duration_ms category assignee_id due_at notify'.split()):raise BridgeError('INVALID_BATCH_TARGET')
        if type(item['title']) is not str or not re.fullmatch('TEST-auto-'+value['nonce']+r'-[a-z0-9-]{1,30}',item['title']) or item['title'] in seen:raise BridgeError('INVALID_BATCH_TITLE')
        seen.add(item['title'])
        if type(item['text']) is not str or not item['text'].strip() or len(item['text'])>2000:raise BridgeError('INVALID_BATCH_TEXT')
        if type(item['duration_ms']) is not int or not 1<=item['duration_ms']<=180000:raise BridgeError('INVALID_BATCH_DURATION')
        if item['category'] not in ('execution','report','confirmation') or type(item['assignee_id']) is not str or not item['assignee_id'] or item['notify'] is not False:raise BridgeError('INVALID_BATCH_ACTION')
        instant(item['due_at']);normalized_hash(item['text'])
    return value


def check_workday_cutoff(end):
    """Reject batch windows ending after 17:20 on Shanghai weekdays."""
    local_end=end.astimezone(ZoneInfo('Asia/Shanghai'))
    if local_end.weekday()<5 and local_end>local_end.replace(hour=17,minute=20,second=0,microsecond=0):raise BridgeError('BATCH_CUTOFF')


def load_batch(state, control):
    """Load an enabled binding-matched batch with an unexpired three-minute window."""
    from pathlib import Path
    cfg=read_private(Path(state)/'config/test-batch.json',131072)
    if type(cfg) is not dict or cfg.get('enabled') is not True or cfg.get('synthetic_batch') is not True:raise BridgeError('BATCH_DISABLED')
    for key in ('instance_id','generation','binding_id','profile_ref','leader_id'):
        if cfg.get(key)!=control[key]:raise BridgeError('BATCH_BINDING_MISMATCH')
    validate_manifest(cfg['manifest'])
    if type(cfg.get('batch_id')) is not str or not re.fullmatch('[a-f0-9]{32}',cfg['batch_id']):raise BridgeError('INVALID_BATCH_ID')
    if type(cfg.get('test_auto_confirm')) is not bool:raise BridgeError('INVALID_BATCH_POLICY')
    start=instant(cfg['window_start']);end=instant(cfg['window_end'])
    if type(cfg.get('deadline')) is not int or cfg['deadline']!=int(end.timestamp()) or (end-start).total_seconds()!=180:raise BridgeError('INVALID_BATCH_WINDOW')
    if cfg['deadline']>control['expires_at']:raise BridgeError('INVALID_BATCH_WINDOW')
    if time.time()>=cfg['deadline']:raise BridgeError('BATCH_EXPIRED')
    check_workday_cutoff(end)
    return cfg


def parse_search(value, cfg):
    """Observed data.minutes/startTime/title/url shape; never personal MCP."""
    if type(value) is not dict or value.get('ok') is not True or value.get('outcome')!='success':raise BridgeError('DISCOVERY_QUERY_FAILED')
    data=value.get('data');meta=value.get('meta')
    if type(data) is not dict or type(meta) is not dict:raise BridgeError('DISCOVERY_SHAPE_INVALID')
    page=meta.get('pagination')
    if type(page) is not dict or data.get('scope')!='mine' or type(data.get('complete')) is not bool or type(page.get('endpoint_exhausted')) is not bool:raise BridgeError('DISCOVERY_SCOPE_OR_COMPLETENESS_INVALID')
    rows=data.get('minutes');count=data.get('count');pages=data.get('pages');scanned=data.get('scannedCount')
    if (type(rows) is not list or type(count) is not int or count!=len(rows) or not 0<=count<=10
            or type(pages) is not int or not 1<=pages<=2 or type(scanned) is not int or not count<=scanned<=5*pages
            or type(page.get('pages')) is not int or page['pages']!=pages
            or type(page.get('items')) is not int or page['items']!=count
            or type(meta.get('count')) is not int or meta['count']!=count):raise BridgeError('DISCOVERY_COUNT_INVALID')
    cursor=page.get('next_token')
    if cursor is not None and (type(cursor) is not str or not cursor or len(cursor)>2048):raise BridgeError('DISCOVERY_CURSOR_INVALID')
    # Provider completeness, endpoint termination and cursor presence must agree.
    complete=data['complete'];exhausted=page['endpoint_exhausted']
    if complete!=exhausted or (complete and cursor is not None) or (not complete and cursor is None):raise BridgeError('DISCOVERY_PAGINATION_CONFLICT')
    wanted={t['title'] for t in cfg['manifest']['targets']};matches=[];other=[]
    start=int(instant(cfg['window_start']).timestamp()*1000);end=int(instant(cfg['window_end']).timestamp()*1000)
    for item in rows:
        if type(item) is not dict:raise BridgeError('DISCOVERY_ITEM_INVALID')
        if item.get('title') not in wanted:
            other.append(item);continue
        resource=item.get('taskUuid');created=item.get('startTime');status=item.get('status')
        if type(resource) is not str or not re.fullmatch('[A-Za-z0-9_-]{1,256}',resource):raise BridgeError('DISCOVERY_ID_INVALID')
        if item.get('url')!='https://shanji.dingtalk.com/app/transcribes/'+resource:raise BridgeError('DISCOVERY_URL_MISMATCH')
        if type(created) is not int or not start<=created<=end:raise BridgeError('DISCOVERY_TIME_MISMATCH')
        if status is not None and type(status) is not int:raise BridgeError('DISCOVERY_STATUS_UNKNOWN')
        matches.append({'resource_id':resource,'title':item['title'],'source_url':item['url'],
                        'provider_start_time_ms':created,'provider_status':status,'readiness_verified':False})
    return {'matches':matches,'pages':pages,'complete':complete,'cursor':cursor,
            'non_target_count':len(other),'non_target_sha256':hashlib.sha256(canonical(other)).hexdigest(),
            'scanned_count':scanned}
