"""Validate the recorded DWS v1.0.65 wire contract for the signed read bridge.
This contract is separate from personal MCP/Dvi and rejects incomplete results.
Provider timestamps and exhausted pagination do not prove recording time or meaning.
"""
from app.bridge_protocol import BridgeError


def integer(value, lo, hi):
    """Return whether the value is an integer, excluding booleans, within the bounds."""
    return type(value) is int and lo <= value <= hi


def basic_result(value, resource_id, expected=None):
    """Validate source-bound metadata and return its conservative local projection."""
    if type(value) is not dict:
        raise BridgeError('DWS_RESPONSE_INVALID')
    if 'ok' in value or 'outcome' in value:
        if value.get('ok') is not True or value.get('outcome') != 'success' or type(value.get('data')) is not dict:
            raise BridgeError('DWS_BASIC_FAILED')
        value = value['data']
    if value.get('taskUuid') != resource_id or value.get('complete') is not True or type(value.get('failureCount')) is not int or value['failureCount'] != 0:
        raise BridgeError('DWS_BASIC_INCOMPLETE')
    basic = value.get('basic')
    if type(basic) is not dict or basic.get('success') is not True or type(basic.get('dingOpenErrcode')) is not int or basic['dingOpenErrcode'] != 0:
        raise BridgeError('DWS_BASIC_FAILED')
    data = basic.get('result')
    if type(data) is not dict or data.get('taskUuid') != resource_id:
        raise BridgeError('SOURCE_ID_MISMATCH')
    if data.get('url') != 'https://shanji.dingtalk.com/app/transcribes/' + resource_id:
        raise BridgeError('SOURCE_ID_MISMATCH')
    if type(data.get('title')) is not str or not data['title'].strip() or len(data['title']) > 500 or not integer(data.get('duration'), 1, 86400000):
        raise BridgeError('DWS_METADATA_INVALID')
    if expected:
        tolerance=expected.get('tolerance_ms',0)
        if not integer(tolerance,0,500) or data['title']!=expected['title'] or abs(data['duration']-expected['duration_ms'])>tolerance:
            raise BridgeError('SOURCE_METADATA_MISMATCH')
    start = data.get('startTime')
    if start is not None and not integer(start, 0, 4102444800000):
        raise BridgeError('DWS_METADATA_INVALID')
    # Preserve provider timing as metadata without treating it as verified recording time.
    return {'resource_id': resource_id, 'title': data['title'], 'source_url': data['url'],
            'duration_ms': data['duration'], 'provider_start_time_ms': start,
            'recorded_at': None, 'recording_time_verified': False}


def transcript_result(value, resource_id):
    """Require exhausted, consistent pagination and return bounded joined paragraph text."""
    if type(value) is not dict or value.get('ok') is not True or value.get('outcome') != 'success':
        raise BridgeError('DWS_TRANSCRIPT_FAILED')
    data = value.get('data'); meta = value.get('meta')
    if type(data) is not dict or type(meta) is not dict:
        raise BridgeError('DWS_RESPONSE_INVALID')
    if data.get('taskUuid') != resource_id:
        raise BridgeError('SOURCE_ID_MISMATCH')
    pagination = meta.get('pagination')
    if data.get('complete') is not True or data.get('direction') != '0' or not integer(data.get('pages'), 1, 5):
        raise BridgeError('DWS_TRANSCRIPT_INCOMPLETE')
    if type(pagination) is not dict or pagination.get('endpoint_exhausted') is not True or type(pagination.get('pages')) is not int or pagination['pages'] != data['pages']:
        raise BridgeError('DWS_TRANSCRIPT_INCOMPLETE')
    # A leftover cursor contradicts an exhausted transcript, even if complete is true.
    if any(pagination.get(k) not in (None, '') for k in ('next_token', 'nextToken', 'cursor')):
        raise BridgeError('DWS_TRANSCRIPT_INCOMPLETE')
    if value.get('partial') or value.get('failures') or data.get('failures'):
        raise BridgeError('DWS_TRANSCRIPT_INCOMPLETE')
    paragraphs = data.get('paragraphList')
    if type(paragraphs) is not list or not 1 <= len(paragraphs) <= 2500 or not integer(data.get('paragraphCount'), 1, 2500) or data['paragraphCount'] != len(paragraphs):
        raise BridgeError('DWS_TRANSCRIPT_EMPTY_OR_INVALID')
    if not integer(data.get('duplicateCount'), 0, 100000) or type(meta.get('count')) is not int or meta['count'] != len(paragraphs) or type(pagination.get('items')) is not int or pagination['items'] != len(paragraphs):
        raise BridgeError('DWS_TRANSCRIPT_COUNT_MISMATCH')
    texts = []; identifiers = set()
    for paragraph in paragraphs:
        if type(paragraph) is not dict or type(paragraph.get('paragraph')) is not str or not paragraph['paragraph'].strip():
            raise BridgeError('TEXT_PROJECTION_INCOMPLETE')
        ident = paragraph.get('paragraphId')
        if ident is not None:
            if not integer(ident, 0, 9223372036854775807) or ident in identifiers:
                raise BridgeError('PARAGRAPH_ID_CONFLICT')
            identifiers.add(ident)
        texts.append(paragraph['paragraph'])
        if sum(map(len, texts)) + len(texts) - 1 > 10000:
            raise BridgeError('TEXT_LIMIT_EXCEEDED')
    return {'text': '\n'.join(texts), 'pages': data['pages'], 'paragraphs': len(texts),
            'pagination_complete': True, 'endpoint_exhausted': True,
            'semantic_completeness': 'unknown'}
