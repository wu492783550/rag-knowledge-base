"""Durable P1 ingestion. MySQL is authoritative; Redis delivery is at least once."""
import hashlib
import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import perf_counter
from uuid import UUID, uuid4, uuid5

from sqlalchemy import delete, insert, select

from rag_api.db import session_scope
from rag_api.ingestion.parser import ParserFailure, parse_isolated
from rag_api.ingestion.storage import put_original, read_original
from rag_api.ingestion.structured import STRUCTURED_CHARACTER_LIMITS, pdf_review_pages
from rag_api.model_config import generate_pair
from rag_api.models import (
    Chunk,
    ChunkTerm,
    Document,
    DocumentVersion,
    IngestionJob,
    KnowledgeBase,
    ModelProfile,
    OutboxEvent,
    utcnow,
)
from rag_api.retrieval.modes import term_keys_v1
from rag_api.settings import get_settings

MAX_ATTEMPTS = 3
ACTIVE = {'parsing', 'chunking'}
LOG_DIRECTORY = Path(__file__).resolve().parents[5] / '.local' / 'logs' / 'ingestion'
logger = logging.getLogger(__name__)


def _write_stage(path, stage, **fields):
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        record = {'timestamp': datetime.now(UTC).isoformat(), 'stage': stage, **fields}
        with path.open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + '\n')
    except OSError:
        logger.warning('ingestion_log_unavailable job_id=%s', path.stem)


def job_view(job, *, can_manage=True):
    can_retry = job.status == 'cancelled' or (
        job.status == 'failed' and job.attempts < MAX_ATTEMPTS
        and (job.retryable or job.error_code == 'parsing_memory_limit'))
    return dict(id=job.id, version_id=job.version_id, status=job.status,
                attempts=job.attempts, error_code=job.error_code,
                can_retry=can_manage and can_retry,
                can_cancel=can_manage and job.status in ACTIVE | {'queued'},
                can_preview_review=can_manage and job.status == 'review_required',
                review_decision=({key: job.review_decision[key] for key in ('checked_text', 'blank_pages', 'omitted_pages')}
                                 if can_manage and job.review_decision and 'checked_text' in job.review_decision else None),
                reviewed_elements=(job.review_decision or {}).get('checked_elements', []) if can_manage else [],
                review_locations=(job.review_locations or {}) if can_manage else {})


def _live_document(db, version):
    doc = db.get(Document, version.document_id)
    kb = db.get(KnowledgeBase, doc.kb_id, with_for_update=True)
    doc = db.get(Document, doc.id, with_for_update=True, populate_existing=True)
    return doc if doc.deleted_at is None and kb.deleted_at is None else None


def _clear_lease(job):
    job.lease_token = job.lease_until = None


def cancel_job(job_id):
    with session_scope() as db:
        job = db.scalar(select(IngestionJob).where(IngestionJob.id == job_id).with_for_update())
        if job is None or not job_view(job)['can_cancel']:
            raise ValueError('job_not_cancellable')
        job.status = 'cancelled'
        _clear_lease(job)
        db.get(DocumentVersion, job.version_id).status = 'cancelled'
        return job_view(job)


def retry_job(job_id):
    with session_scope() as db:
        job = db.scalar(select(IngestionJob).where(IngestionJob.id == job_id).with_for_update())
        if job is None or not job_view(job)['can_retry']:
            raise ValueError('job_not_retryable')
        version = db.get(DocumentVersion, job.version_id)
        if version.dedupe_active is None or not _live_document(db, version):
            raise ValueError('job_not_retryable')
        if job.status == 'cancelled':
            job.attempts = 0
        job.status, version.status = 'queued', 'queued'
        job.error_code, job.next_attempt_at = None, None
        job.review_locations = None
        db.add(OutboxEvent(workspace_id=job.workspace_id, job_id=job.id))
        return job_view(job)


def process_job(job_id):
    token = str(uuid4())
    with session_scope() as db:
        job = db.scalar(select(IngestionJob).where(IngestionJob.id == job_id).with_for_update())
        if job is None or job.status != 'queued' or job.attempts >= MAX_ATTEMPTS:
            return
        version = db.get(DocumentVersion, job.version_id)
        doc = _live_document(db, version)
        if doc is None:
            job.status = version.status = 'cancelled'
            return
        job.attempts += 1
        job.status = version.status = 'parsing'
        job.lease_token = token
        job.lease_until = utcnow() + timedelta(seconds=get_settings().parsing_timeout_seconds + 90)
        key, filename, content_hash = version.original_key, doc.filename, version.content_hash
        profile = (version.parser_version, version.chunker_version.split(':', 1)[0])
        segment_rules = version.segment_rules
        decision = job.review_decision
        version_id = version.id
        generation_model = (db.get(ModelProfile, version.generation_model_id)
                            if version.generation_model_id else None)
        attempt, trace_id = job.attempts, job.trace_id
    started = perf_counter()
    trace_file = LOG_DIRECTORY / f'{UUID(str(job_id))}.jsonl'
    _write_stage(trace_file, 'started', attempt=attempt, trace_id=trace_id, profile=profile[1])
    artifact_hash = None
    needs_review = False
    review_pages = {}

    def save_parsed(parsed):
        nonlocal artifact_hash, needs_review, review_pages
        needs_review = parsed['ready_for_indexing'] is not True
        review_pages = pdf_review_pages(parsed.get('review_reasons', [])) if needs_review else {}
        payload = json.dumps(parsed, ensure_ascii=False, sort_keys=True).encode('utf-8')
        artifact_hash = hashlib.sha256(payload).hexdigest()
        with session_scope() as db:
            # Cleanup takes this same job lock before invalidating its lease.
            job = db.get(IngestionJob, job_id, with_for_update=True)
            if job.lease_token == token and job.status == 'parsing':
                put_original(f'{key}.parsed.{artifact_hash}.json', payload, 'application/json')

    try:
        if decision:
            artifact_hash = decision['artifact_sha256']
            with session_scope() as db:
                rows = db.scalars(select(Chunk).where(Chunk.version_id == version_id).order_by(Chunk.ordinal)).all()
                if not rows or any(row.location.get('artifact_sha256') != artifact_hash for row in rows):
                    raise ParserFailure('invalid_document')
                chunks = [dict(reviewed_id=row.id, text=row.text, ordinal=row.ordinal, text_hash=row.text_hash,
                               heading_path=row.heading_path, location=row.location['rag_source_v1']) for row in rows]
        else:
            data = read_original(key)
            if hashlib.sha256(data).hexdigest() != content_hash:
                raise ParserFailure('content_hash_mismatch')
            _write_stage(trace_file, 'source_loaded', size_bytes=len(data),
                         elapsed_ms=round((perf_counter() - started) * 1000))
            settings = get_settings()
            options = {}
            if profile in STRUCTURED_CHARACTER_LIMITS:
                options = dict(parser_command=settings.document_parser_command, save_parsed=save_parsed,
                               memory_bytes=settings.structured_parser_memory_bytes,
                               cpu_seconds=settings.parsing_timeout_seconds)
            if segment_rules:
                options['segment_rules'] = segment_rules
            chunks = parse_isolated(data, filename, timeout=settings.parsing_timeout_seconds,
                                    parser_version=profile[0], chunker_version=profile[1],
                                    trace_file=trace_file, **options)
        _write_stage(trace_file, 'chunks_prepared', chunks=len(chunks),
                     elapsed_ms=round((perf_counter() - started) * 1000))
        with session_scope() as db:
            job = db.scalar(select(IngestionJob).where(IngestionJob.id == job_id).with_for_update())
            if job.lease_token != token or job.status != 'parsing':
                return
            job.status = db.get(DocumentVersion, job.version_id).status = 'chunking'
        for chunk in chunks if generation_model and not needs_review else ():
            with session_scope() as db:
                job = db.get(IngestionJob, job_id, with_for_update=True)
                if job.lease_token != token or job.status != 'chunking':
                    return
                job.lease_until = utcnow() + timedelta(seconds=90)
            try:
                chunk['qa'] = generate_pair(generation_model, chunk['text'],
                                            (segment_rules or {}).get('qa_language') or 'zh-CN')
            except Exception as exc:
                raise RuntimeError('qa_generation_failed') from exc
        with session_scope() as db:
            job = db.scalar(select(IngestionJob).where(IngestionJob.id == job_id).with_for_update())
            if job.lease_token != token or job.status != 'chunking':
                return
            version = db.get(DocumentVersion, job.version_id)
            if not _live_document(db, version):
                job.status = version.status = 'cancelled'
                _clear_lease(job)
                return
            db.execute(delete(Chunk).where(Chunk.version_id == version.id))
            postings = []
            for chunk in chunks:
                location = {'source': filename}
                if artifact_hash is not None:
                    location.update(rag_source_v1=chunk['location'], artifact_sha256=artifact_hash)
                else:
                    location['location'] = chunk['location']
                if 'qa' in chunk:
                    location['qa'] = chunk['qa']
                chunk_id = chunk.get('reviewed_id') or str(uuid5(UUID(version.id), chunk['chunk_id']))
                db.add(Chunk(id=chunk_id,
                             workspace_id=job.workspace_id, version_id=version.id,
                             ordinal=chunk['ordinal'], text=chunk['text'],
                             location=location,
                             heading_path=chunk['heading_path'], text_hash=chunk['text_hash']))
                if not needs_review:
                    postings.extend({'term': term, 'chunk_id': chunk_id} for term in
                                    term_keys_v1(chunk.get('qa', {}).get('question', '') + ' ' + chunk['text']))
            db.flush()
            for start in range(0, len(postings), 2000):
                db.execute(insert(ChunkTerm), postings[start:start + 2000])
            status = 'review_required' if needs_review else 'preview_ready'
            job.status = version.status = status
            if not decision:
                job.review_locations = review_pages or None
            job.error_code, job.retryable, job.next_attempt_at = None, False, None
            _clear_lease(job)
        _write_stage(trace_file, status, elapsed_ms=round((perf_counter() - started) * 1000))
    except Exception as exc:
        # No exception payloads or source text enter durable/public errors.
        permanent = isinstance(exc, ParserFailure) or (
            isinstance(exc, ValueError) and str(exc) == 'document_too_large')
        code = exc.code if isinstance(exc, ParserFailure) else (
            'document_too_large' if permanent else
            'qa_generation_failed' if str(exc) == 'qa_generation_failed' else
            'ingestion_dependency_unavailable')
        with session_scope() as db:
            job = db.scalar(select(IngestionJob).where(IngestionJob.id == job_id).with_for_update())
            if job.lease_token != token:
                return
            job.status = db.get(DocumentVersion, job.version_id).status = 'failed'
            job.error_code, job.retryable = code, not permanent and job.attempts < MAX_ATTEMPTS
            job.review_locations = exc.review_locations if code == 'quality_review_required' else None
            job.next_attempt_at = utcnow() + timedelta(seconds=10 * job.attempts) if job.retryable else None
            _clear_lease(job)
        _write_stage(trace_file, 'failed', error_code=code,
                     elapsed_ms=round((perf_counter() - started) * 1000))


def recover_jobs():
    """Reconcile crashes, lost broker messages, and bounded transient retries."""
    recovered = 0
    with session_scope() as db:
        jobs = db.scalars(select(IngestionJob).where(
            IngestionJob.status.in_(['queued', 'parsing', 'chunking', 'failed'])
        ).with_for_update(skip_locked=True)).all()
        now = utcnow()
        for job in jobs:
            expired = job.status in ACTIVE and job.lease_until and job.lease_until < now
            due = job.status == 'failed' and job.retryable and job.next_attempt_at and job.next_attempt_at <= now
            if expired or due:
                if job.attempts >= MAX_ATTEMPTS:
                    job.status = db.get(DocumentVersion, job.version_id).status = 'failed'
                    job.error_code, job.retryable = 'attempts_exhausted', False
                    _clear_lease(job)
                    continue
                job.status = db.get(DocumentVersion, job.version_id).status = 'queued'
                job.next_attempt_at = None
                _clear_lease(job)
                recovered += 1
            if job.status != 'queued':
                continue
            pending = db.scalar(select(OutboxEvent).where(
                OutboxEvent.job_id == job.id, OutboxEvent.published_at.is_(None)))
            latest = db.scalar(select(OutboxEvent).where(OutboxEvent.job_id == job.id)
                               .order_by(OutboxEvent.published_at.desc()).limit(1))
            if pending is None and (expired or due or latest is None or (
                    latest.published_at and latest.published_at < now - timedelta(seconds=30))):
                db.add(OutboxEvent(workspace_id=job.workspace_id, job_id=job.id))
    return recovered


def dispatch_outbox():
    from rag_api.ingestion.tasks import celery_app
    with session_scope() as db:
        events = [(e.id, e.job_id, j.version_id, j.trace_id) for e, j in db.execute(
            select(OutboxEvent, IngestionJob).join(IngestionJob, IngestionJob.id == OutboxEvent.job_id)
            .where(OutboxEvent.published_at.is_(None)).limit(100))]
    sent = 0
    for event_id, job_id, version_id, trace_id in events:
        error = None
        try:
            celery_app.send_task('rag.ingestion.process', args=[job_id], queue='ingestion',
                                 headers={'schema_version': 1, 'version_id': version_id,
                                          'trace_id': trace_id})
        except Exception:
            error = 'broker_unavailable'
        with session_scope() as db:
            event = db.get(OutboxEvent, event_id)
            event.publish_attempts += 1
            event.last_error = error
            if error is None:
                event.published_at = utcnow()
                sent += 1
    return sent
