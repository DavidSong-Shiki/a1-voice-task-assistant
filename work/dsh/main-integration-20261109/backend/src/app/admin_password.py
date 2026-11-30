"""Password entry for the existing admin-only personal session boundary.
The admin center registers login/logout routes backed by personal-auth sessions.
The module CLI writes private scrypt configuration; passwords stay out of output."""
from app import platform_fs as pfs
import argparse
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import tempfile
from datetime import datetime, timezone

from fastapi import Depends, Request
from fastapi.responses import JSONResponse
from pydantic import Field
from sqlalchemy import select, text

from app import demo_mvp as m, personal_auth as auth
from app.config import settings
from app.models import Record, now
from app.service import unpack


def read_config(path):
    """Return validated private scrypt settings, or None for unreadable or unsafe input."""
    try:
        fd = os.open(path, os.O_RDONLY | pfs.NOFOLLOW | pfs.NONBLOCK)
        with os.fdopen(fd, encoding='utf-8') as stream:
            mode = os.fstat(stream.fileno()).st_mode
            if not stat.S_ISREG(mode) or not pfs.private_mode(mode):
                return None
            cfg = json.load(stream)
        if (type(cfg) is not dict or type(cfg.get('version')) is not int or cfg['version'] != 1
                or cfg.get('username') != 'admin' or cfg.get('algorithm') != 'scrypt'
                or any(type(cfg.get(k)) is not int or cfg[k] != v for k, v in (('n', 32768), ('r', 8), ('p', 1)))
                or not isinstance(cfg.get('salt'), str) or not re.fullmatch('[0-9a-fA-F]{32}', cfg['salt'])
                or not isinstance(cfg.get('hash'), str) or not re.fullmatch('[0-9a-fA-F]{64}', cfg['hash'])):
            return None
        return cfg
    except (OSError, ValueError, TypeError, UnicodeError):
        return None


def verify(cfg, username, password):
    """Check a password and username against validated scrypt settings using constant-time comparisons."""
    digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(cfg['salt']),
                            n=32768, r=8, p=1, maxmem=67108864, dklen=32)
    # Perform the password digest comparison even when the supplied username is wrong.
    valid = hmac.compare_digest(digest, bytes.fromhex(cfg['hash']))
    return hmac.compare_digest(username.encode(), cfg['username'].encode()) and valid


def make_config(username, password):
    """Generate salted scrypt settings for an admin password of the accepted length."""
    if username != 'admin' or not 8 <= len(password) <= 128:
        raise ValueError('Invalid administrator credentials')
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=32768, r=8, p=1,
                            maxmem=67108864, dklen=32)
    return {'version': 1, 'username': 'admin', 'algorithm': 'scrypt',
            'n': 32768, 'r': 8, 'p': 1, 'salt': salt.hex(), 'hash': digest.hex()}


class Login(m.Strict):
    """Bound the username and password fields accepted by the admin login endpoint."""
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


def register(app):
    """Register password login and session logout on the personal application."""
    @app.post('/api/v1/admin/auth/login')
    def login(body: Login, req: Request, db=Depends(m.dbdep)):
        """Rate-limit password attempts and issue an admin-only session on valid credentials."""
        cfg, policy = auth.policy()
        # Serialize failure counters and session issuance across concurrent login attempts.
        db.execute(text('BEGIN IMMEDIATE'))
        outcome = 'invalid'
        response = None
        try:
            auth.rate(db, req, 'admin_password_login', 10)
        except m.HTTPException:
            outcome = 'throttled'
            response = JSONResponse({'error': {'code': 'AUTH_THROTTLED', 'message': 'AUTH_THROTTLED'}}, status_code=429)
        key = auth.sha('admin_password_failures')
        row = db.scalar(select(Record).where(Record.organization_id == m.ORG,
                        Record.kind == 'personal_rate', Record.dedup == key))
        failures = unpack(row) if row else {'count': 0, 'first_at': now(), 'locked_until': None}
        at = datetime.now(timezone.utc)
        locked = failures.get('locked_until')
        if locked and datetime.fromisoformat(locked) > at:
            outcome = 'locked'
            response = JSONResponse({'error': {'code': 'ADMIN_LOGIN_LOCKED', 'message': 'ADMIN_LOGIN_LOCKED'},
                                     'retry_after_seconds': math.ceil((datetime.fromisoformat(locked) - at).total_seconds())}, status_code=429)
        if response is None:
            password_config = read_config(Path(os.environ['PILOT_PRIVATE_CONFIG']).parent / 'admin-password.json')
            if password_config is None:
                response = JSONResponse({'error': {'code': 'ADMIN_PASSWORD_NOT_CONFIGURED', 'message': 'ADMIN_PASSWORD_NOT_CONFIGURED'}}, status_code=503)
            else:
                if locked:
                    failures = {'count': 0, 'first_at': now(), 'locked_until': None}
                if verify(password_config, body.username, body.password):
                    outcome = 'success'
                    failures = {'count': 0, 'first_at': now(), 'locked_until': None}
                    prior = req.cookies.get(auth.SESSION)
                    # Revoke the prior cookie-backed session before issuing a fresh admin session.
                    if prior:
                        old = db.scalar(select(Record).where(Record.kind == 'personal_session', Record.dedup == auth.sha(prior)))
                        if old:
                            value = unpack(old); value['revoked'] = True
                            old.data = json.dumps(value); old.version += 1
                    token = secrets.token_urlsafe(32); csrf = secrets.token_urlsafe(24)
                    m._new(db, 'personal_session', {'generation': policy['generation'], 'instance_id': settings.instance_id,
                           'organization_id': cfg['organization_id'], 'owner_sha256': auth.sha(cfg['owner_user_id']),
                           'csrf_sha256': auth.sha(csrf), 'expires_at': auth.stamp(43200), 'revoked': False,
                           'admin_password_login': True}, auth.sha(token))
                    response = JSONResponse({'mode': 'admin', 'csrf_token': csrf})
                    response.set_cookie(auth.SESSION, token, max_age=43200, secure=True, httponly=True, samesite='strict', path='/')
                    response.set_cookie(auth.CSRF, csrf, max_age=43200, secure=True, samesite='strict', path='/')
                else:
                    if failures['count'] == 0:
                        failures['first_at'] = now()
                    failures['count'] += 1
                    # Five failures lock the shared admin entry for 900 seconds.
                    if failures['count'] >= 5:
                        failures['locked_until'] = auth.stamp(900)
                    response = JSONResponse({'error': {'code': 'ADMIN_LOGIN_INVALID', 'message': 'ADMIN_LOGIN_INVALID'}}, status_code=401)
                if row:
                    row.data = json.dumps(failures); row.version += 1
                else:
                    m._new(db, 'personal_rate', failures, key)
        m._new(db, 'personal_auth_audit', {'event': 'admin_password_login', 'outcome': outcome,
                                        'at': now(), 'generation': policy['generation']})
        db.commit()
        return response

    @app.post('/api/v1/admin/auth/logout')
    def logout(req: Request, db=Depends(m.dbdep)):
        """Authenticate and revoke the current session, then clear its browser cookies."""
        auth.authenticate(db, req, settings.instance_id)
        row = db.scalar(select(Record).where(Record.kind == 'personal_session', Record.dedup == auth.sha(req.cookies[auth.SESSION])))
        value = unpack(row); value['revoked'] = True
        row.data = json.dumps(value); row.version += 1
        db.commit()
        response = JSONResponse({'ok': True})
        response.delete_cookie(auth.SESSION, secure=True, httponly=True, samesite='strict', path='/')
        response.delete_cookie(auth.CSRF, secure=True, samesite='strict', path='/')
        return response


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest='command', required=True)
    command = sub.add_parser('set')
    command.add_argument('--file', required=True)
    args = parser.parse_args()
    if sys.stdin.isatty():
        import termios
        terminal = termios.tcgetattr(sys.stdin.fileno())
        hidden = terminal.copy()
        # Restore terminal echo in finally even if password input fails.
        hidden[3] &= ~termios.ECHO
        try:
            termios.tcsetattr(sys.stdin.fileno(), termios.TCSANOW, hidden)
            password = sys.stdin.readline()
        finally:
            termios.tcsetattr(sys.stdin.fileno(), termios.TCSANOW, terminal)
    else:
        password = sys.stdin.readline()
    password = password.removesuffix('\n').removesuffix('\r')
    try:
        config = make_config('admin', password)
    except ValueError:
        parser.exit(1, 'Password length must be 8-128 characters.\n')
    target = Path(args.file)
    temporary = None
    try:
        try:
            fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            # Replace existing configurations from a private sibling temporary file.
            fd, temporary = tempfile.mkstemp(prefix='.admin-password-', dir=target.parent)
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            pfs.chmod_private(stream.fileno())
            json.dump(config, stream)
        if temporary:
            os.replace(temporary, target)
            temporary = None
    finally:
        if temporary:
            os.unlink(temporary)
    print('{"ok":true,"username":"admin"}')
