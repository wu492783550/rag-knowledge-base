"""Durable publication requests and the shared active-version switch."""
from fastapi import HTTPException
from sqlalchemy import func, select

from rag_api.db import session_scope
from rag_api.knowledge import authorize_document
from rag_api.model_config import default_model
from rag_api.models import (
    Chunk,
    Document,
    DocumentVersion,
    FirstPublication,
    IndexGeneration,
    IngestionJob,
    KnowledgeBase,
    ModelProfile,
    User,
    utcnow,
)
from rag_api.retrieval.service import configured, fingerprint
from rag_api.security import Principal


def _has_legacy_table_review(db, version_id):
    job = db.scalar(select(IngestionJob).where(IngestionJob.version_id == version_id))
    if job and (job.review_decision or {}).get('checked_text') is True:
        return False
    return db.scalar(select(Chunk.id).where(
        Chunk.version_id == version_id,
        func.json_contains(func.json_extract(Chunk.location, '$.rag_source_v1.spans[*].table_review'), 'true') == 1,
    ).limit(1)) is not None


def create_index(db, principal, version, *, reuse_ready=False):
    if version.status != 'preview_ready' or _has_legacy_table_review(db, version.id):
        raise HTTPException(409)
    document = db.get(Document, version.document_id)
    kb = db.get(KnowledgeBase, document.kb_id)
    model = (db.get(ModelProfile, kb.embedding_model_id) if kb.embedding_model_id
             else default_model(db, principal.workspace_id, 'embedding'))
    settings = configured(model)
    profile = fingerprint(settings)
    reusable = ('queued', 'building', 'ready') if reuse_ready else ('queued', 'building')
    existing = db.scalar(select(IndexGeneration).where(
        IndexGeneration.version_id == version.id, IndexGeneration.profile == profile,
        IndexGeneration.status.in_(reusable),
    ).order_by((IndexGeneration.status == 'ready').desc(), IndexGeneration.id).limit(1).with_for_update())
    if existing:
        return existing
    row = IndexGeneration(workspace_id=version.workspace_id, version_id=version.id, profile=profile,
                          collection=settings.collection, qdrant_url=settings.qdrant_url,
                          embedding_model_id=model.id if model else None)
    db.add(row)
    db.flush()
    return row


def lock_document_for_publication(db, principal, document_id):
    document = authorize_document(db, principal, document_id, True)
    db.get(KnowledgeBase, document.kb_id, with_for_update=True, populate_existing=True)
    db.get(Document, document_id, with_for_update=True, populate_existing=True)
    return authorize_document(db, principal, document_id, True)


def set_publication(db, document, generation, expected_generation):
    row = db.get(IndexGeneration, generation, with_for_update=True, populate_existing=True)
    version = db.get(DocumentVersion, row.version_id) if row else None
    if version is None or version.document_id != document.id:
        raise HTTPException(404)
    model = db.get(ModelProfile, row.embedding_model_id) if row.embedding_model_id else None
    if (document.active_generation_id != expected_generation or version.dedupe_active is None
            or version.status == 'review_required' or _has_legacy_table_review(db, version.id)
            or row.status != 'ready' or row.profile != fingerprint(configured(model))):
        raise HTTPException(409)
    if document.active_generation_id and document.active_generation_id != row.id:
        previous = db.get(IndexGeneration, document.active_generation_id, with_for_update=True)
        previous.retired_at = utcnow()
        if previous.version_id != version.id:
            db.get(DocumentVersion, previous.version_id).retired_at = previous.retired_at
    row.retired_at = version.retired_at = None
    if document.active_generation_id != row.id:
        document.published_at = utcnow()
    document.active_generation_id = row.id
    request = db.get(FirstPublication, document.id, with_for_update=True)
    if request and request.target_version_id == version.id:
        request.generation_id = row.id
        request.status = 'published'
        request.error_code = None
    return row


def _latest_version(db, document_id):
    return db.scalar(select(DocumentVersion).where(
        DocumentVersion.document_id == document_id, DocumentVersion.dedupe_active.is_(True),
    ).order_by(DocumentVersion.created_at.desc(), DocumentVersion.id.desc()).limit(1))


def queue_upload_publication(db, principal, document, version):
    """Called in the upload transaction with the owning document locked."""
    request = db.get(FirstPublication, document.id)
    if request is None:
        request = FirstPublication(document_id=document.id)
        db.add(request)
    request.target_version_id = version.id
    request.expected_generation_id = document.active_generation_id
    request.generation_id = None
    request.requested_by = principal.id
    request.status, request.error_code = 'pending', None
    return request


def request_first_publication(db, principal, document_id):
    document = lock_document_for_publication(db, principal, document_id)
    request = db.get(FirstPublication, document_id)
    version = _latest_version(db, document_id)
    if document.disabled or version is None:
        raise HTTPException(409)
    if version.status == 'review_required':
        raise HTTPException(409, detail='document_review_required')
    if version.status != 'preview_ready':
        raise HTTPException(409)
    if request and request.status == 'pending' and request.generation_id:
        return request
    if document.active_generation_id and (
        request is None or request.status == 'published' or request.target_version_id != version.id
        or request.expected_generation_id != document.active_generation_id
    ):
        raise HTTPException(409)
    request = queue_upload_publication(db, principal, document, version)
    index = create_index(db, principal, version, reuse_ready=True)
    request.generation_id = index.id
    return request


def _lock_request(db, document_id):
    document = db.get(Document, document_id)
    db.get(KnowledgeBase, document.kb_id, with_for_update=True, populate_existing=True)
    db.refresh(document, with_for_update=True)
    return document, db.get(FirstPublication, document_id)


def _publication_principal(db, request, document, version):
    user = db.get(User, request.requested_by)
    if user is None or not user.active:
        raise HTTPException(403)
    principal = Principal(user.id, user.workspace_id, user.username, user.role, '', '')
    authorize_document(db, principal, document.id, True)
    latest = _latest_version(db, document.id)
    if document.disabled or latest is None or latest.id != version.id:
        raise HTTPException(409)
    return principal


def _fail_publication(request, exc):
    request.status = 'failed'
    if exc.status_code in (403, 404):
        request.error_code = 'publication_forbidden'
    elif exc.status_code == 503:
        request.error_code = 'publication_model_unavailable'
    else:
        request.error_code = 'publication_conflict'


def prepare_upload_publications():
    with session_scope() as db:
        ids = db.scalars(select(FirstPublication.document_id).join(
            DocumentVersion, DocumentVersion.id == FirstPublication.target_version_id,
        ).where(FirstPublication.status == 'pending', FirstPublication.generation_id.is_(None),
                DocumentVersion.status == 'preview_ready')
            .order_by(FirstPublication.document_id).limit(25)).all()
    for document_id in ids:
        with session_scope() as db:
            document, request = _lock_request(db, document_id)
            if request.status != 'pending' or request.generation_id is not None:
                continue
            version = db.get(DocumentVersion, request.target_version_id)
            if version.status != 'preview_ready':
                continue
            try:
                principal = _publication_principal(db, request, document, version)
                if document.active_generation_id != request.expected_generation_id:
                    raise HTTPException(409)
                request.generation_id = create_index(db, principal, version, reuse_ready=True).id
            except HTTPException as exc:
                _fail_publication(request, exc)


def finish_first_publications():
    with session_scope() as db:
        document_ids = db.scalars(select(FirstPublication.document_id).join(
            IndexGeneration, IndexGeneration.id == FirstPublication.generation_id,
        ).where(FirstPublication.status == 'pending',
                IndexGeneration.status.not_in(('queued', 'building')))
            .order_by(FirstPublication.document_id).limit(25)).all()
    for document_id in document_ids:
        with session_scope() as db:
            document, request = _lock_request(db, document_id)
            if request.status != 'pending' or request.generation_id is None:
                continue
            generation = db.get(IndexGeneration, request.generation_id, with_for_update=True)
            if generation.status in ('queued', 'building'):
                continue
            if generation.status != 'ready':
                request.status, request.error_code = 'failed', generation.error_code or 'index_build_failed'
                continue
            try:
                version = db.get(DocumentVersion, generation.version_id)
                _publication_principal(db, request, document, version)
                if document.active_generation_id != generation.id:
                    set_publication(db, document, generation.id, request.expected_generation_id)
            except HTTPException as exc:
                _fail_publication(request, exc)
            else:
                request.status, request.error_code = 'published', None
