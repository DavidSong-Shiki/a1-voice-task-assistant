"""Validate the legacy upload result used by the ASR worker.
Pinned v1.0.65 +upload emits a top-level business payload, not an outcome envelope.
Reject wrapped or error-bearing responses before trusting the upload operation."""
from app.bridge_protocol import BridgeError


def upload_payload(value):
    """Return a legacy minutes.upload payload or reject an unverified response shape."""
    if type(value) is not dict:
        raise BridgeError('ASR_UPLOAD_UNVERIFIED')
    # The pinned upload wire format is not the standard success-envelope contract.
    if 'ok' in value or 'outcome' in value or value.get('error') is not None:
        raise BridgeError('ASR_UPLOAD_UNVERIFIED')
    payload=value
    if payload.get('operation')!='minutes.upload':
        raise BridgeError('ASR_UPLOAD_UNVERIFIED')
    return payload
