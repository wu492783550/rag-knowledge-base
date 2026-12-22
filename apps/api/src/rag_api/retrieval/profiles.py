"""Frozen strategy revisions shared by search, questions and evaluation."""
from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from rag_api.db import session_scope
from rag_api.knowledge import access_level, authorize_kb
from rag_api.models import KnowledgeBase, RetrievalProfile
from rag_api.retrieval.service import RerankStatus, RetrievalMode, RetrievalRound, search
from rag_api.security import capabilities


class StrategyConfig(BaseModel):
    semantic_weight: float | None = Field(default=None, ge=0, le=1)
    score_threshold: float | None = Field(default=None, ge=0, le=1)
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)

    mode: RetrievalMode = 'keyword'
    rerank: bool = False
    limit: int = Field(default=5, ge=1, le=20)
    context_tokens: int = Field(default=2048, ge=512, le=8192)
    allow_fallback: bool = True
    max_rounds: int = Field(default=1, ge=1, le=2)


class ProfileInput(StrategyConfig):
    name: str = Field(min_length=1, max_length=80)


class ProfileView(ProfileInput):
    model_config = ConfigDict(from_attributes=True)

    id: str
    revision: int


class ProfilesView(BaseModel):
    items: list[ProfileView]
    can_manage: bool


class RetrievalInfo(BaseModel):
    profile_id: str | None
    revision: int | None
    mode: RetrievalMode
    effective_mode: RetrievalMode
    rerank_status: RerankStatus
    rounds: int
    execution: list[RetrievalRound]
    limit: int | None = None
    max_rounds: int | None = None


def _revisions(kb_id):
    return (select(RetrievalProfile).where(RetrievalProfile.kb_id == kb_id)
            .order_by(RetrievalProfile.revision.desc()))


def list_profiles(principal, kb_id):
    with session_scope() as db:
        kb = authorize_kb(db, principal, kb_id)
        return ProfilesView(
            items=[ProfileView.model_validate(row) for row in db.scalars(_revisions(kb.id))],
            can_manage=access_level(db, principal, kb) == 'maintain'
            and 'knowledge.maintain' in capabilities(principal.role),
        )


def save_profile(principal, kb_id, payload):
    with session_scope() as db:
        authorize_kb(db, principal, kb_id, maintain=True)
        # Serialize revision allocation on the owning knowledge base.
        db.get(KnowledgeBase, kb_id, with_for_update=True, populate_existing=True)
        authorize_kb(db, principal, kb_id, maintain=True)
        latest = db.scalar(_revisions(kb_id).limit(1))
        row = RetrievalProfile(kb_id=kb_id, revision=latest.revision + 1 if latest else 1,
                               **payload.model_dump())
        db.add(row)
        db.flush()
        return ProfileView.model_validate(row)


def run_retrieval(principal, kb_id, query, payload, request):
    mode = payload.mode
    limit = getattr(payload, 'limit', None)
    rerank = getattr(payload, 'rerank', None)
    controls = getattr(payload, 'retrieval_overrides', None)
    overrides = controls.model_dump(exclude_none=True) if controls else {}
    if payload.profile_id or all(value is None for value in (mode, limit, rerank)):
        with session_scope() as db:
            authorize_kb(db, principal, kb_id)
            if payload.profile_id:
                row = db.get(RetrievalProfile, payload.profile_id)
                if row is None or row.kb_id != kb_id:
                    raise HTTPException(404)
            else:
                row = db.scalar(_revisions(kb_id).limit(1))
            strategy = ProfileView.model_validate(row) if row is not None else None
        if strategy is not None:
            strategy = strategy.model_copy(update=overrides)
            hits, info = execute_strategy(principal, kb_id, query, strategy, request)
            return hits, info, strategy
    strategy = StrategyConfig(mode=mode or 'keyword', limit=limit or 5,
                              rerank=bool(rerank), allow_fallback=False)
    strategy = strategy.model_copy(update=overrides)
    hits, info = execute_strategy(principal, kb_id, query, strategy, request)
    return hits, info, strategy


def execute_strategy(principal, kb_id, query, strategy, request: Request, *, rounds=1):
    execution = RetrievalRound(number=rounds, effective_mode=strategy.mode)
    profile = strategy if isinstance(strategy, ProfileView) else None
    previous = getattr(request.state, 'retrieval', None)
    history = [*previous.execution, execution] if previous else [execution]
    info = RetrievalInfo(profile_id=profile.id if profile else None,
                         revision=profile.revision if profile else None,
                         mode=strategy.mode, effective_mode=strategy.mode,
                         rerank_status='skipped', rounds=rounds, execution=history,
                         limit=strategy.limit, max_rounds=strategy.max_rounds)
    request.state.retrieval = info
    try:
        hits = search(principal, kb_id, query, strategy.limit, strategy.mode, strategy.rerank,
                      allow_fallback=strategy.allow_fallback if profile else None,
                      execution=execution, semantic_weight=strategy.semantic_weight,
                      score_threshold=strategy.score_threshold)
    finally:
        info.effective_mode = execution.effective_mode
        info.rerank_status = execution.rerank_status
    return hits, info
