"""Build preview-only plans from discovered personal-MCP input schemas.
There is no transport/token I/O, outputSchema or verified object identity.
Therefore no response parser, cursor generator, transcript-completion claim or draft
writer is provided; link validation comes from minutes_link_import.
"""
import hashlib
from pathlib import Path

from app.minutes_link_import import candidate_id

SCHEMA_FILE = Path(__file__).with_name('minutes_read_schemas.json')


def target_not_located_projection():
    """No result in an approved bounded lookup is not proof of nonexistence."""
    return {'state': 'target_not_located', 'code': 'TARGET_NOT_LOCATED',
            'automatic_retry_allowed': False, 'list_fallback_allowed': False,
            'draft_allowed': False,
            'message': '授权的有限时间窗口内未找到目标。不能据此判断记录不存在；已停止并等待映射与时间语义核查，不自动扩大查询。'}


def classify_tool_failure(result):
    """Inspect MCP error envelope only, never interpret a success body.

    Tool text is untrusted data. Return fixed local messages/codes; do not emit
    raw explanations or execute suggested retries, listings or permission steps.
    """
    if type(result) is not dict or result.get('isError') is not True:
        return {'state': 'response_unverified', 'code': 'SUCCESS_SCHEMA_UNVERIFIED',
                'automatic_retry_allowed': False, 'list_fallback_allowed': False,
                'draft_allowed': False}
    content = result.get('content')
    texts = [item['text'] for item in content[:20]
             if type(item) is dict and item.get('type') == 'text'
             and type(item.get('text')) is str and len(item['text']) <= 10000] if type(content) is list else []
    # Observed in the one authorized metadata call; not a general ownership test.
    denied = any('outside the range this integration can access' in text for text in texts)
    return {
        'state': 'access_range_denied' if denied else 'remote_tool_error',
        'code': 'ACCESS_RANGE_DENIED' if denied else 'MCP_TOOL_ERROR',
        'automatic_retry_allowed': False,
        'list_fallback_allowed': False,
        'draft_allowed': False,
        'identity_verified': False,
        'ownership_verified': False,
        'message': ('当前账号或个人集成无法访问此候选听记。原因尚未核实，已停止并等待接口差异核查；不自动重试。'
                    if denied else '远端工具返回错误，读取已停止；不自动重试或查询列表。'),
    }


def build_preview(source_url):
    """Build a schema-fingerprinted, bounded single-link plan without executing remote calls."""
    target = candidate_id(source_url)
    return {
        'preview_only': True,
        'real_request_count': 0,
        'authorization_required': 'B_single_object_content_read',
        'candidate_resource_id': target,
        'object_mapping_verified': False,
        'input_schema_sha256': hashlib.sha256(SCHEMA_FILE.read_bytes()).hexdigest(),
        'output_schema_available': False,
        'metadata_request': {
            'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
            'params': {'name': 'get_minutes_basic_info', 'arguments': {'taskUuid': target}},
        },
        'transcription_after_metadata_verification_only': {
            'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call',
            'params': {'name': 'get_minutes_transcription',
                       'arguments': {'taskUuid': target, 'direction': 0, 'maxResults': 200}},
        },
        'pagination_rule': {
            'completion_field_described': 'hasMore',
            'cursor_field_described': 'nextToken',
            'response_shape_verified': False,
            'direction_fixed': 0,
            'cursor_policy': 'unchanged_from_verified_response_only',
        },
        'limits': {'content_requests': 6, 'pages': 5, 'characters': 10000,
                   'seconds': 60, 'response_bytes_per_page': 262144,
                   'automatic_retries': 0},
        'forbidden': ['list', 'search', 'latest', 'summary_substitution',
                      'audio_download', 'write', 'refresh', 'shell', 'model_upload'],
    }
