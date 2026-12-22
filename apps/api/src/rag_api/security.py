import hashlib
import secrets
from dataclasses import dataclass

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import HTTPException, Request

from rag_api.db import session_scope
from rag_api.models import Session, User, utcnow

PASSWORDS = PasswordHasher()
COOKIE_NAME = 'rag_session'


def hash_password(password: str) -> str:
    return PASSWORDS.hash(password)


def verify_password(encoded: str, password: str) -> bool:
    try:
        return PASSWORDS.verify(encoded, password)
    except (VerificationError, InvalidHashError):
        return False


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def capabilities(role: str) -> list[str]:
    result = ['knowledge.read']
    if role in ('admin', 'maintainer'):
        result += ['knowledge.create', 'knowledge.maintain']
    if role == 'admin':
        result += ['users.manage', 'groups.manage', 'models.manage', 'request_logs.read']
    return result


@dataclass
class Principal:
    id: str
    workspace_id: str
    username: str
    role: str
    session_id: str
    csrf_token: str


def current_principal(request: Request) -> Principal:
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        raise HTTPException(401)
    from sqlalchemy import select
    with session_scope() as db:
        session = db.scalar(select(Session).where(Session.token_hash == token_hash(token)))
        if session is None or session.expires_at <= utcnow():
            raise HTTPException(401)
        user = db.get(User, session.user_id)
        if not user or not user.active or user.workspace_id != session.workspace_id:
            raise HTTPException(401)
        request.state.workspace_id = user.workspace_id
        request.state.user_id = user.id
        if request.method not in ('GET', 'HEAD', 'OPTIONS'):
            supplied = request.headers.get('x-csrf-token', '')
            if not secrets.compare_digest(supplied, session.csrf_token):
                raise HTTPException(403)
        return Principal(user.id, user.workspace_id, user.username, user.role,
                         session.id, session.csrf_token)


def require_feature(principal: Principal, capability: str):
    if capability not in capabilities(principal.role):
        raise HTTPException(403)


class UploadBodyGuard:
    """Authenticate before receiving upload bytes; bound input before multipart parsing."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        import re
        import tempfile
        from pathlib import Path

        from starlette.concurrency import run_in_threadpool

        from rag_api.main import error_response
        from rag_api.settings import get_settings

        if (scope['type'] != 'http' or scope['method'] != 'POST'
                or not re.fullmatch(r'/api/v1/knowledge-bases/[^/]+/documents', scope['path'])):
            return await self.app(scope, receive, send)
        request = Request(scope)
        request.state.request_log_route = '/api/v1/knowledge-bases/{kb_id}/documents'
        try:
            # Shared authentication checks cookie, expiration, current user and CSRF.
            await run_in_threadpool(current_principal, request)
        except HTTPException as exc:
            code, message = ('unauthorized', 'Authentication required.') if exc.status_code == 401 else ('forbidden', 'Access denied.')
            return await error_response(request, exc.status_code, code, message)(scope, receive, send)
        # Bound multipart framing too: excess parts/headers cannot consume unbounded disk.
        maximum = get_settings().upload_max_bytes + 65536
        lengths = request.headers.getlist('content-length')
        invalid_length = len(lengths) > 1
        try:
            declared = int(lengths[0]) if lengths else None
            invalid_length = invalid_length or (declared is not None and declared < 0)
        except ValueError:
            invalid_length = True
            declared = None
        if invalid_length or (declared is not None and declared > maximum):
            return await error_response(request, 413, 'upload_too_large', 'File exceeds upload limit.')(scope, receive, send)
        # Receive once into a bounded, private D: spool. Multipart only sees a complete,
        # validated request; overflow/disconnect closes this file before parser creation.
        temp_dir = Path(__file__).resolve().parents[4] / '.local' / 'tmp'
        temp_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.SpooledTemporaryFile(max_size=65536, dir=temp_dir) as buffered:
            size = 0
            while True:
                message = await receive()
                if message['type'] == 'http.disconnect':
                    return
                data = message.get('body', b'')
                size += len(data)
                if size > maximum:
                    return await error_response(request, 413, 'upload_too_large', 'File exceeds upload limit.')(scope, receive, send)
                await run_in_threadpool(buffered.write, data)
                if not message.get('more_body', False):
                    break
            if declared is not None and declared != size:
                return await error_response(request, 413, 'upload_too_large', 'Invalid upload length.')(scope, receive, send)
            await run_in_threadpool(buffered.seek, 0)
            remaining = size
            terminal_delivered = False
            async def bounded_receive():
                nonlocal remaining, terminal_delivered
                if remaining:
                    data = await run_in_threadpool(buffered.read, min(65536, remaining))
                    remaining -= len(data)
                    terminal_delivered = remaining == 0
                    return {'type': 'http.request', 'body': data, 'more_body': remaining > 0}
                if not terminal_delivered:
                    terminal_delivered = True
                    return {'type': 'http.request', 'body': b'', 'more_body': False}
                return await receive()
            await self.app(scope, bounded_receive, send)
