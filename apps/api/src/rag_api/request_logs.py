"""Capture safe HTTP metadata and expose scoped administrator queries."""
import logging
from datetime import UTC
from time import perf_counter
from typing import Annotated, Literal
from uuid import uuid4

from anyio import CancelScope
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import AwareDatetime, BaseModel
from sqlalchemy import func, or_, select
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import MutableHeaders
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from rag_api.db import session_scope
from rag_api.models import RequestLog, utcnow
from rag_api.retrieval.profiles import RetrievalInfo
from rag_api.schemas import Page
from rag_api.security import Principal, current_principal, require_feature

Method = Literal['GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS', 'TRACE', 'CONNECT', 'OTHER']
_METHODS = frozenset(Method.__args__)
_logger = logging.getLogger(__name__)


def _persist(entry: RequestLog):
    try:
        with session_scope() as db:
            db.add(entry)
    except Exception:
        # Keep the original response available during storage failures.
        _logger.error('request_log_write_failed trace_id=%s', entry.trace_id)


class RequestLogMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope['type'] != 'http':
            await self.app(scope, receive, send)
            return

        from rag_api.main import error_response

        request = Request(scope)
        started_at = utcnow()
        started = perf_counter()
        trace_id = uuid4().hex
        request.state.trace_id = trace_id
        status = None
        completed = False

        async def trace_send(message: Message):
            nonlocal status, completed
            if message['type'] == 'http.response.start':
                status = message['status']
                MutableHeaders(scope=message)['x-trace-id'] = trace_id
            await send(message)
            if message['type'] == 'http.response.pathsend' or (
                message['type'] == 'http.response.body' and not message.get('more_body')
            ):
                completed = True

        try:
            await self.app(scope, receive, trace_send)
        except Exception:
            if status is not None:
                raise
            response = error_response(
                request, 500, 'internal_error', 'An unexpected error occurred.',
            )
            await response(scope, receive, trace_send)
        finally:
            route = getattr(scope.get('route'), 'path', None)
            if isinstance(scope.get('endpoint'), StaticFiles):
                route = '/assets/{path}'
            method = scope['method']
            retrieval = getattr(request.state, 'retrieval', None)
            entry = RequestLog(
                trace_id=trace_id, started_at=started_at,
                workspace_id=getattr(request.state, 'workspace_id', None),
                user_id=getattr(request.state, 'user_id', None),
                method=method if method in _METHODS else 'OTHER',
                route=route or getattr(request.state, 'request_log_route', '(unmatched)'),
                status_code=status if completed and status is not None else 499,
                duration_ms=round((perf_counter() - started) * 1000),
                error_code=getattr(request.state, 'error_code', None),
                retrieval=retrieval.model_dump() if retrieval else None,
            )
            with CancelScope(shield=True):
                await run_in_threadpool(_persist, entry)


class RequestLogView(BaseModel):
    trace_id: str
    started_at: AwareDatetime
    method: Method
    route: str
    status_code: int
    duration_ms: int
    user_id: str | None
    error_code: str | None
    retrieval: RetrievalInfo | None


router = APIRouter(prefix='/api/v1')


@router.get('/request-logs', response_model=Page[RequestLogView], operation_id='listRequestLogs',
            openapi_extra={'x-access': 'session'})
def list_request_logs(
    principal: Annotated[Principal, Depends(current_principal)],
    trace_id: Annotated[str | None, Query(pattern='^[0-9a-f]{32}$')] = None,
    user_id: Annotated[str | None, Query(min_length=1, max_length=36)] = None,
    method: Method | None = None,
    route: Annotated[str | None, Query(min_length=1, max_length=255)] = None,
    status_code: Annotated[int | None, Query(ge=100, le=599)] = None,
    started_from: AwareDatetime | None = None,
    started_to: AwareDatetime | None = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
):
    require_feature(principal, 'request_logs.read')
    if started_from and started_to and started_from > started_to:
        raise HTTPException(422)
    conditions = [or_(RequestLog.workspace_id == principal.workspace_id,
                      RequestLog.workspace_id.is_(None))]
    for column, value in (
        (RequestLog.trace_id, trace_id), (RequestLog.user_id, user_id),
        (RequestLog.method, method), (RequestLog.status_code, status_code),
    ):
        if value is not None:
            conditions.append(column == value)
    if route:
        conditions.append(RequestLog.route.contains(route, autoescape=True))
    if started_from:
        conditions.append(RequestLog.started_at >= started_from.astimezone(UTC).replace(tzinfo=None))
    if started_to:
        conditions.append(RequestLog.started_at <= started_to.astimezone(UTC).replace(tzinfo=None))
    with session_scope() as db:
        total = db.scalar(select(func.count()).select_from(RequestLog).where(*conditions))
        rows = db.scalars(
            select(RequestLog).where(*conditions)
            .order_by(RequestLog.started_at.desc(), RequestLog.trace_id.desc()).offset(offset).limit(limit)
        )
        items = [
            RequestLogView(
                trace_id=row.trace_id, started_at=row.started_at.replace(tzinfo=UTC),
                method=row.method, route=row.route, status_code=row.status_code,
                duration_ms=row.duration_ms, user_id=row.user_id, error_code=row.error_code,
                retrieval=row.retrieval,
            )
            for row in rows
        ]
    return Page(items=items, total=total, offset=offset, limit=limit)
