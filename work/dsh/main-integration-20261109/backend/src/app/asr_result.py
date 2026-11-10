"""Pinned v1.0.65 +upload emits a legacy top-level business payload."""
from app.bridge_protocol import BridgeError


def upload_payload(value):
    if type(value) is not dict:
        raise BridgeError('ASR_UPLOAD_UNVERIFIED')
    if 'ok' in value or 'outcome' in value or value.get('error') is not None:
        raise BridgeError('ASR_UPLOAD_UNVERIFIED')
    payload=value
    if payload.get('operation')!='minutes.upload':
        raise BridgeError('ASR_UPLOAD_UNVERIFIED')
    return payload
