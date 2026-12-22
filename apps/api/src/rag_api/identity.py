import secrets
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError

from rag_api import schemas as s
from rag_api.access_revision import check_revision, revision
from rag_api.db import session_scope
from rag_api.models import Group, GroupMember, Session, User, utcnow
from rag_api.security import (
    COOKIE_NAME,
    Principal,
    capabilities,
    current_principal,
    hash_password,
    require_feature,
    token_hash,
    verify_password,
)
from rag_api.settings import get_settings

router = APIRouter(prefix='/api/v1')
P = Annotated[Principal, Depends(current_principal)]
Offset = Annotated[int, Query(ge=0)]
Limit = Annotated[int, Query(ge=1, le=100)]
PRIVATE = {'x-access': 'session'}


def user_view(user):
    return s.UserView(id=user.id, username=user.username, role=user.role,
                      capabilities=capabilities(user.role))


@router.post('/auth/login', response_model=s.SessionView, operation_id='login',
             openapi_extra={'x-access': 'public'})
def login(data: s.LoginInput, request: Request, response: Response):
    origin = request.headers.get('origin')
    if not origin or origin not in get_settings().allowed_origins:
        raise HTTPException(403)
    import redis
    client = redis.Redis.from_url(get_settings().redis_url, socket_timeout=3)
    # Hash identifiers so Redis never receives plaintext usernames or credentials.
    address = request.client.host if request.client else 'unknown'
    for identifier, maximum in [(address, 200), (address + ':' + data.username, 10)]:
        key = 'rag:login:' + token_hash(identifier)
        count = client.incr(key)
        if count == 1:
            client.expire(key, 60)
        if count > maximum:
            raise HTTPException(429)
    with session_scope() as db:
        user = db.scalar(select(User).where(User.username == data.username, User.active.is_(True)))
        if not user or not verify_password(user.password_hash, data.password):
            raise HTTPException(401, detail='invalid_credentials')
        lifetime = timedelta(hours=12)
        token, csrf = secrets.token_urlsafe(48), secrets.token_hex(32)
        db.add(Session(workspace_id=user.workspace_id, user_id=user.id,
                       token_hash=token_hash(token), csrf_token=csrf,
                       expires_at=utcnow() + lifetime))
        result = s.SessionView(user=user_view(user), csrf_token=csrf)
    request.state.workspace_id = user.workspace_id
    request.state.user_id = user.id
    response.set_cookie(COOKIE_NAME, token, httponly=True, secure=get_settings().cookie_secure,
                        samesite='strict', max_age=int(lifetime.total_seconds()), path='/api/v1')
    return result


@router.get('/auth/session', response_model=s.SessionView, operation_id='getSession', openapi_extra=PRIVATE)
def session(principal: P):
    return s.SessionView(user=user_view(principal), csrf_token=principal.csrf_token)


@router.post('/auth/logout', status_code=204, operation_id='logout', openapi_extra=PRIVATE)
def logout(principal: P, response: Response):
    with session_scope() as db:
        db.execute(delete(Session).where(Session.id == principal.session_id))
    response.delete_cookie(COOKIE_NAME, path='/api/v1')


@router.get('/users', response_model=s.Page[s.UserView], operation_id='listUsers', openapi_extra=PRIVATE)
def users(principal: P, offset: Offset = 0, limit: Limit = 20):
    require_feature(principal, 'users.manage')
    with session_scope() as db:
        scope = User.workspace_id == principal.workspace_id
        total = db.scalar(select(func.count()).select_from(User).where(scope))
        items = db.scalars(select(User).where(scope).order_by(User.id).offset(offset).limit(limit))
        return s.Page(items=[user_view(u) for u in items], total=total, offset=offset, limit=limit)


@router.post('/users', response_model=s.UserView, status_code=201, operation_id='createUser', openapi_extra=PRIVATE)
def create_user(data: s.UserInput, principal: P):
    require_feature(principal, 'users.manage')
    try:
        with session_scope() as db:
            user = User(workspace_id=principal.workspace_id, username=data.username,
                        role=data.role, password_hash=hash_password(data.password))
            db.add(user)
            db.flush()
            return user_view(user)
    except IntegrityError as exc:
        raise HTTPException(409) from exc


def group_views(db, groups):
    members = {group.id: [] for group in groups}
    if members:
        for group_id, user_id in db.execute(
            select(GroupMember.group_id, GroupMember.user_id)
            .where(GroupMember.group_id.in_(members)).order_by(GroupMember.user_id)
        ):
            members[group_id].append(user_id)
    return [s.GroupView(id=g.id, name=g.name, member_ids=members[g.id],
                        revision=revision(members[g.id])) for g in groups]


@router.get('/groups', response_model=s.Page[s.GroupView], operation_id='listGroups', openapi_extra=PRIVATE)
def groups(principal: P, offset: Offset = 0, limit: Limit = 20):
    require_feature(principal, 'groups.manage')
    with session_scope() as db:
        scope = Group.workspace_id == principal.workspace_id
        total = db.scalar(select(func.count()).select_from(Group).where(scope))
        items = db.scalars(select(Group).where(scope).order_by(Group.id).offset(offset).limit(limit))
        return s.Page(items=group_views(db, items.all()), total=total, offset=offset, limit=limit)


@router.post('/groups', response_model=s.GroupView, status_code=201, operation_id='createGroup', openapi_extra=PRIVATE)
def create_group(data: s.GroupInput, principal: P):
    require_feature(principal, 'groups.manage')
    try:
        with session_scope() as db:
            group = Group(workspace_id=principal.workspace_id, name=data.name)
            db.add(group)
            db.flush()
            return group_views(db, [group])[0]
    except IntegrityError as exc:
        raise HTTPException(409) from exc


@router.put('/groups/{group_id}/members', response_model=s.GroupView,
            operation_id='setGroupMembers', openapi_extra=PRIVATE)
def members(group_id: str, data: s.MembersInput, principal: P):
    require_feature(principal, 'groups.manage')
    with session_scope() as db:
        group = db.get(Group, group_id, with_for_update=True)
        if not group or group.workspace_id != principal.workspace_id:
            raise HTTPException(404)
        check_revision(data.revision, group_views(db, [group])[0].revision)
        ids = set(data.member_ids)
        valid = set(db.scalars(select(User.id).where(User.id.in_(ids),
                              User.workspace_id == principal.workspace_id)))
        if ids != valid:
            raise HTTPException(422)
        db.execute(delete(GroupMember).where(GroupMember.group_id == group.id))
        db.add_all([GroupMember(workspace_id=principal.workspace_id, group_id=group.id,
                                user_id=id) for id in ids])
        db.flush()
        return group_views(db, [group])[0]
