"""Expire retired versions and Qdrant generations after their rollback window."""
import logging
from datetime import timedelta

from sqlalchemy import delete, or_, select

from rag_api.db import session_scope
from rag_api.ingestion.storage import delete_version_objects
from rag_api.model_config import embedding_settings
from rag_api.models import (
    Chunk,
    Document,
    DocumentVersion,
    IndexGeneration,
    IngestionJob,
    KnowledgeBase,
    ModelProfile,
    utcnow,
)
from rag_api.retrieval.service import fingerprint
from rag_api.settings import get_settings
from rag_core.vector import VectorIndex

log = logging.getLogger(__name__)
BATCH_SIZE = 10
RETRY_DELAY = timedelta(minutes=5)


def _can_retry(row, now):
    return or_(row.cleanup_retry_at.is_(None), row.cleanup_retry_at <= now)


def _mark_expired_version(version_id, cutoff):
    with session_scope() as db:
        job = db.scalar(select(IngestionJob).where(IngestionJob.version_id == version_id).with_for_update())
        version = db.get(DocumentVersion, version_id)
        document = db.get(Document, version.document_id, with_for_update=True)
        db.refresh(version)
        if (version.dedupe_active is None or version.retired_at is None or version.retired_at > cutoff):
            return
        active = db.get(IndexGeneration, document.active_generation_id) if document.active_generation_id else None
        if active and active.version_id == version_id:
            if document.deleted_at is None and db.get(KnowledgeBase, document.kb_id).deleted_at is None:
                return
            document.active_generation_id = None
        version.dedupe_active = None
        version.status = 'purging'
        if job is not None:
            job.status, job.retryable, job.next_attempt_at = 'purged', False, None
            job.lease_token = job.lease_until = None


def _claim_generation(generation_id, now, cutoff):
    with session_scope() as db:
        row = db.get(IndexGeneration, generation_id)
        version = db.get(DocumentVersion, row.version_id)
        document = db.get(Document, version.document_id, with_for_update=True)
        db.refresh(version)
        db.refresh(row, with_for_update=True)
        expired = row.retired_at is not None and row.retired_at <= cutoff
        if (document.active_generation_id == row.id or row.status == 'purged'
                or (row.cleanup_retry_at and row.cleanup_retry_at > now)
                or not (expired or version.dedupe_active is None or row.status == 'purging')):
            return None
        row.status = 'purging'
        row.cleanup_retry_at = now + RETRY_DELAY
        row.lease_token = row.lease_until = None
        return row


def _remove_generation(row):
    base = get_settings().retrieval
    if base is None or (row.qdrant_url and row.qdrant_url != base.qdrant_url):
        raise ValueError('qdrant_cleanup_configuration_mismatch')
    if row.collection:
        settings = base.model_copy(update={'collection': row.collection})
    else:
        with session_scope() as db:
            model = db.get(ModelProfile, row.embedding_model_id) if row.embedding_model_id else None
            settings = embedding_settings(model)
        if settings is None or fingerprint(settings) != row.profile:
            raise ValueError('legacy_qdrant_cleanup_configuration_mismatch')
    VectorIndex(settings).delete_generation(row.workspace_id, row.id)
    with session_scope() as db:
        current = db.get(IndexGeneration, row.id, with_for_update=True)
        current.status = 'purged'
        current.indexed_chunks = 0
        current.error_code = current.cleanup_retry_at = None


def _remove_version(version_id, now):
    with session_scope() as db:
        row = db.get(DocumentVersion, version_id, with_for_update=True)
        if row.status != 'purging' or (row.cleanup_retry_at and row.cleanup_retry_at > now):
            return
        row.cleanup_retry_at = now + RETRY_DELAY
        key = row.original_key
    delete_version_objects(key)
    with session_scope() as db:
        row = db.get(DocumentVersion, version_id, with_for_update=True)
        db.execute(delete(Chunk).where(Chunk.version_id == version_id))
        row.status = 'purged'
        row.cleanup_retry_at = None


def purge_expired():
    now = utcnow()
    cutoff = now - timedelta(days=get_settings().document_retention_days)
    with session_scope() as db:
        versions = list(db.scalars(select(DocumentVersion.id).where(
            DocumentVersion.retired_at <= cutoff, DocumentVersion.dedupe_active.is_(True),
        ).order_by(DocumentVersion.retired_at, DocumentVersion.id).limit(BATCH_SIZE)))
    for version_id in versions:
        _mark_expired_version(version_id, cutoff)
    with session_scope() as db:
        generations = list(db.scalars(select(IndexGeneration.id)
            .join(DocumentVersion, DocumentVersion.id == IndexGeneration.version_id)
            .join(Document, Document.id == DocumentVersion.document_id)
            .where(IndexGeneration.status != 'purged', _can_retry(IndexGeneration, now),
                   or_(Document.active_generation_id.is_(None), Document.active_generation_id != IndexGeneration.id),
                   or_(IndexGeneration.retired_at <= cutoff, DocumentVersion.dedupe_active.is_(None),
                       IndexGeneration.status == 'purging'))
            .order_by(IndexGeneration.retired_at, IndexGeneration.id).limit(BATCH_SIZE)))
    for generation_id in generations:
        row = _claim_generation(generation_id, now, cutoff)
        if row is not None:
            try:
                _remove_generation(row)
            except Exception:
                log.warning('Index cleanup will retry for generation %s', generation_id)
    with session_scope() as db:
        versions = list(db.scalars(select(DocumentVersion.id).where(
            DocumentVersion.status == 'purging', _can_retry(DocumentVersion, now),
        ).order_by(DocumentVersion.retired_at, DocumentVersion.id).limit(BATCH_SIZE)))
    for version_id in versions:
        try:
            _remove_version(version_id, now)
        except Exception:
            log.warning('Object cleanup will retry for version %s', version_id)
