"""Durable index builds. Only the SQL publication pointer controls visibility."""
import hashlib
from datetime import timedelta
from functools import partial
from math import isfinite
from typing import Literal
from uuid import UUID, uuid4, uuid5

import httpx
from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select

from rag_api.db import session_scope
from rag_api.knowledge import access_level, authorize_kb, visible_document_filter
from rag_api.model_config import default_model, embedding_settings, rerank_candidates
from rag_api.models import (
    Chunk,
    ChunkTerm,
    Document,
    DocumentVersion,
    IndexGeneration,
    KnowledgeBase,
    ModelProfile,
    utcnow,
)
from rag_api.retrieval.modes import index_units, term_keys_v1
from rag_api.settings import get_settings
from rag_core.retrieval import Candidate, MissingRanker, Pipeline, Unavailable, weighted_rrf
from rag_core.vector import EmbeddingInputTooLong, NativeEmbeddings, VectorIndex

BATCH_SIZE = 4
MAX_ATTEMPTS = 3
LEASE = timedelta(minutes=4)

RetrievalMode = Literal['keyword', 'dense', 'hybrid']
RerankStatus = Literal['skipped', 'applied', 'unavailable']
ProviderError = (httpx.HTTPError, KeyError, IndexError, ValueError, TypeError, AttributeError)


class RetrievalRound(BaseModel):
    number: int
    effective_mode: RetrievalMode
    dense: Literal['skipped', 'applied', 'unavailable'] = 'skipped'
    keyword: Literal['skipped', 'applied'] = 'skipped'
    fusion: bool = False
    rerank_status: RerankStatus = 'skipped'


def configured(model=None):
    settings = embedding_settings(model)
    if settings is None:
        raise HTTPException(503)
    return settings


def fingerprint(settings):
    payload = settings.model_dump_json(exclude={
        'embedding_api_key', 'embedding_timeout_seconds', 'qdrant_api_key',
    })
    return hashlib.sha256(payload.encode()).hexdigest()


def point_id(generation_id, chunk_id, unit=0):
    name = f'{chunk_id}:{unit}' if unit else chunk_id
    return str(uuid5(UUID(generation_id), name))


def _locked(db, generation_id):
    return db.get(IndexGeneration, generation_id, with_for_update=True)


def _claim(generation_id):
    with session_scope() as db:
        row = _locked(db, generation_id)
        now = utcnow()
        if not row or not (
            row.status == 'queued' or row.status == 'building' and row.lease_until <= now
        ):
            return None
        model = db.get(ModelProfile, row.embedding_model_id) if row.embedding_model_id else None
        settings = configured(model)
        if row.attempts >= MAX_ATTEMPTS or row.profile != fingerprint(settings):
            row.status = 'failed'
            row.error_code = ('attempts_exhausted' if row.attempts >= MAX_ATTEMPTS
                              else 'index_configuration_mismatch')
            row.lease_token = row.lease_until = None
            row.retired_at = now
            return None
        version = db.get(DocumentVersion, row.version_id)
        document = db.get(Document, version.document_id)
        kb = db.get(KnowledgeBase, document.kb_id)
        if document.deleted_at or kb.deleted_at or version.dedupe_active is None:
            row.status = 'failed'
            row.error_code = 'not_found'
            row.lease_token = row.lease_until = None
            row.retired_at = now
            return None
        row.status = 'building'
        row.collection, row.qdrant_url = settings.collection, settings.qdrant_url
        row.lease_token = str(uuid4())
        row.lease_until = now + LEASE
        row.attempts += 1
        row.error_code = None
        return row.lease_token, version.id, row.workspace_id, kb.id, row.indexed_chunks, settings, version.mode


def _checkpoint(generation_id, token, *, count=None, status='building', error=None):
    with session_scope() as db:
        row = _locked(db, generation_id)
        if row.lease_token != token or row.status != 'building':
            return False
        if count is not None:
            row.indexed_chunks = count
        row.status = status
        row.error_code = error
        row.lease_until = utcnow() + LEASE if status == 'building' else None
        if status != 'building':
            row.lease_token = None
            row.retired_at = utcnow()
        return True


def _write_batch(generation_id, token, index, points, count):
    # Fence the bounded Qdrant write against a concurrent cleanup claim.
    with session_scope() as db:
        row = _locked(db, generation_id)
        if row.lease_token != token or row.status != 'building':
            return False
        index.upsert(points)
        row.indexed_chunks = count
        row.lease_until = utcnow() + LEASE
        return True


def build_index(generation_id):
    if get_settings().retrieval is None or not (claim := _claim(generation_id)):
        return
    token, version_id, workspace_id, kb_id, completed, settings, mode = claim
    where = (Chunk.version_id == version_id, Chunk.workspace_id == workspace_id)
    order = (Chunk.ordinal, Chunk.id)
    try:
        with session_scope() as db:
            chunks = list(db.scalars(select(Chunk).where(*where).order_by(*order)))
        units = [(chunk.id, unit, text) for chunk in chunks
                 for unit, text in enumerate(index_units(mode, chunk.text, chunk.location))]
        if not units:
            raise ValueError('empty_index')
        index = VectorIndex(settings)
        index.ensure_collection()
        embeddings = NativeEmbeddings(settings)
        for offset in range(completed, len(units), BATCH_SIZE):
            if not _checkpoint(generation_id, token):
                return
            batch = units[offset:offset + BATCH_SIZE]
            vectors = embeddings.embed_documents([text for _, _, text in batch])
            points = [
                {'id': point_id(generation_id, chunk_id, unit), 'vector': vector,
                 'payload': {'workspace_id': workspace_id, 'kb_id': kb_id,
                             'generation_id': generation_id, 'chunk_id': chunk_id, 'unit': unit}}
                for (chunk_id, unit, _), vector in zip(batch, vectors, strict=True)
            ]
            if not _write_batch(generation_id, token, index, points, offset + len(batch)):
                return
        index.verify(generation_id, [point_id(generation_id, key, unit) for key, unit, _ in units])
        _checkpoint(generation_id, token, status='ready')
    except EmbeddingInputTooLong:
        _checkpoint(generation_id, token, status='failed', error='embedding_input_too_long')
    except Exception:
        _checkpoint(generation_id, token, status='failed', error='index_build_failed')


def dispatch_indexes():
    if get_settings().retrieval is None:
        return
    from rag_api.ingestion.tasks import celery_app

    now = utcnow()
    with session_scope() as db:
        rows = list(db.scalars(select(IndexGeneration).where(
            (IndexGeneration.dispatched_at.is_(None)
             | (IndexGeneration.dispatched_at < now - timedelta(seconds=30))),
            (IndexGeneration.status == 'queued')
            | ((IndexGeneration.status == 'building') & (IndexGeneration.lease_until <= now)),
        ).order_by(IndexGeneration.dispatched_at).limit(25).with_for_update(skip_locked=True)))
        ids = [row.id for row in rows]
        for row in rows:
            row.dispatched_at = now
    for generation_id in ids:
        celery_app.send_task('rag.retrieval.build', args=[generation_id], queue='ingestion')


def active_generations(db, kb, principal):
    return (
        select(IndexGeneration.id, DocumentVersion.id, IndexGeneration.embedding_model_id,
               IndexGeneration.profile)
        .join(Document, Document.active_generation_id == IndexGeneration.id)
        .join(DocumentVersion, (DocumentVersion.id == IndexGeneration.version_id)
              & (DocumentVersion.document_id == Document.id))
        .where(Document.kb_id == kb.id, Document.workspace_id == principal.workspace_id,
               visible_document_filter(principal, access_level(db, principal, kb)),
               Document.deleted_at.is_(None), Document.disabled.is_(False),
               DocumentVersion.dedupe_active.is_not(None), DocumentVersion.status != 'review_required',
               IndexGeneration.status == 'ready')
    )


def _active(db, kb, principal):
    return db.execute(active_generations(db, kb, principal)).all()


def _embedding_profiles(db, active):
    profiles = {}
    for generation, _, model_id, profile in active:
        if profile not in profiles:
            model = db.get(ModelProfile, model_id) if model_id else None
            settings = configured(model)
            if fingerprint(settings) != profile:
                raise HTTPException(503, detail='provider_unavailable')
            profiles[profile] = (settings, [])
        profiles[profile][1].append(generation)
    return profiles


def _dense_points(profiles, query, workspace_id, kb_id, limit):
    points = []
    for settings, generations in profiles.values():
        try:
            vector = NativeEmbeddings(settings).embed_query(query)
        except EmbeddingInputTooLong:
            raise
        except ProviderError as exc:
            raise HTTPException(503, detail='embedding_service_unavailable') from exc
        try:
            batch = VectorIndex(settings).query(vector, workspace_id, kb_id, generations, limit)
            for point in batch:
                payload = point['payload']
                if (not isinstance(payload['chunk_id'], str) or not isinstance(payload['generation_id'], str)
                        or not isinstance(point['id'], str) or not isfinite(point['score'])
                        or type(payload.get('unit', 0)) is not int):
                    raise ValueError('invalid_vector_result')
            points.extend(batch)
        except ProviderError as exc:
            raise HTTPException(503, detail='provider_unavailable') from exc
    return sorted(points, key=lambda point: point['score'], reverse=True)


class KnowledgeRetrieval:
    """Request-scoped adapters. Only MySQL can resolve a candidate to readable text."""

    def __init__(self, principal, kb_id):
        self.principal = principal
        self.kb_id = kb_id
        self.workspace_id = principal.workspace_id

    def allowed(self, db):
        kb = authorize_kb(db, self.principal, self.kb_id)
        return active_generations(db, kb, self.principal).with_only_columns(
            IndexGeneration.id.label('generation'), DocumentVersion.id.label('version'),
        ).subquery()

    def dense(self, query, limit):
        try:
            with session_scope() as db:
                kb = authorize_kb(db, self.principal, self.kb_id)
                active = _active(db, kb, self.principal)
                if not active:
                    return []
                profiles = _embedding_profiles(db, active)
            points = _dense_points(profiles, query, self.workspace_id, self.kb_id, limit)
        except HTTPException as exc:
            if exc.status_code != 503:
                raise
            raise Unavailable from exc
        candidates = {}
        for point in points:
            payload = point['payload']
            key = payload['chunk_id'], payload['generation_id']
            if point['id'] == point_id(key[1], key[0], payload.get('unit', 0)):
                candidates.setdefault(key, Candidate(*key, point['score']))
        return list(candidates.values())

    def keyword(self, query, limit):
        with session_scope() as db:
            allowed = self.allowed(db)
            rows = db.execute(
                select(ChunkTerm.chunk_id, allowed.c.generation, func.count())
                .join(Chunk, Chunk.id == ChunkTerm.chunk_id)
                .join(allowed, allowed.c.version == Chunk.version_id)
                .where(ChunkTerm.term.in_(term_keys_v1(query)), Chunk.workspace_id == self.workspace_id)
                .group_by(ChunkTerm.chunk_id, allowed.c.generation)
                .order_by(func.count().desc(), ChunkTerm.chunk_id).limit(limit)
            )
            return [Candidate(*row) for row in rows]

    def authorize(self, candidates):
        with session_scope() as db:
            allowed = self.allowed(db)
            keys = {(r.chunk_id, r.generation_id) for r in candidates}
            if not keys:
                return {}
            rows = db.execute(
                select(Chunk, allowed.c.generation)
                .join(allowed, allowed.c.version == Chunk.version_id)
                .where(Chunk.id.in_({key for key, _ in keys}), Chunk.workspace_id == self.workspace_id)
            )
            return {(c.id, generation): {
                'chunk_id': c.id, 'version_id': c.version_id, 'generation_id': generation,
                'text': c.location.get('qa', {}).get('answer', c.text), 'location': c.location,
                'source_url': f'/api/v1/versions/{c.version_id}/source',
            } for c, generation in rows if (c.id, generation) in keys}

    def rerank(self, query, hits):
        with session_scope() as db:
            kb = authorize_kb(db, self.principal, self.kb_id)
            model = (db.get(ModelProfile, kb.rerank_model_id) if kb.rerank_model_id
                     else default_model(db, self.workspace_id, 'rerank'))
        if model is None:
            raise MissingRanker
        try:
            return rerank_candidates(model, query, hits)
        except (*ProviderError, RuntimeError) as exc:
            raise Unavailable from exc


def search(principal, kb_id, query, limit, mode, rerank, *, allow_fallback, execution, semantic_weight=None, score_threshold=None):
    adapter = KnowledgeRetrieval(principal, kb_id)
    options = {}
    if mode == 'hybrid' and semantic_weight is not None and not rerank:
        options['fusion'] = partial(weighted_rrf, weight=semantic_weight)
    pipeline = Pipeline(adapter.dense, adapter.keyword, adapter.authorize, adapter.rerank, **options)
    try:
        hits = pipeline.run(query, mode, limit, rerank, allow_fallback, execution)
        if score_threshold is None:
            return hits
        scale = 1
        if execution.rerank_status != 'applied':
            if execution.effective_mode == 'keyword':
                scale = 61
            elif execution.effective_mode == 'hybrid' and not options:
                scale = 61 / 2
        return [hit for hit in hits if hit['score'] * scale >= score_threshold]
    except Unavailable as exc:
        if isinstance(exc.__cause__, HTTPException):
            raise exc.__cause__ from None
        raise HTTPException(503, detail='provider_unavailable') from exc
