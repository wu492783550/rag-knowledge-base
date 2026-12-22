"""Real MySQL/S3/Redis tests. Use only the isolated rag_p1_test database."""
import hashlib
import os
import time
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest


@pytest.fixture
def job_factory(monkeypatch):
    if not os.path.exists('.local/test-app.json'):
        pytest.skip('requires isolated test-app configuration')
    from rag_api.db import get_engine, session_scope
    from rag_api.models import Document, DocumentVersion, IngestionJob, KnowledgeBase, Workspace
    from rag_api.settings import get_settings
    monkeypatch.setenv('RAG_CONFIG_FILE', '.local/test-app.json')
    get_settings.cache_clear()
    get_engine.cache_clear()
    assert get_settings().mysql.database == 'rag_p1_test'

    created = []

    def create(data=b'# Heading\n\nModel X-200 power 5 kW.', suffix='.md', store=True):
        from rag_api.ingestion.storage import put_original
        ids = [str(uuid4()) for _ in range(5)]
        workspace, kb, doc, version, job = ids
        key = f'test-ingestion/{version}{suffix}'
        if store:
            put_original(key, data)
        with session_scope() as db:
            db.add(Workspace(id=workspace, name='ingestion test'))
            db.flush()
            db.add(KnowledgeBase(id=kb, workspace_id=workspace, name='ingestion test'))
            db.flush()
            db.add(Document(id=doc, workspace_id=workspace, kb_id=kb, filename='source' + suffix))
            db.flush()
            db.add(DocumentVersion(id=version, workspace_id=workspace, document_id=doc,
                                   content_hash=hashlib.sha256(data).hexdigest(), original_key=key))
            db.flush()
            db.add(IngestionJob(id=job, workspace_id=workspace, version_id=version))
        created.append(job)
        return job, version
    yield create
    with session_scope() as db:
        for job_id in created:
            job = db.get(IngestionJob, job_id)
            if job and job.status in {'queued', 'parsing', 'chunking', 'failed'}:
                job.status, job.retryable = 'cancelled', False
    get_engine().dispose()
    get_engine.cache_clear()
    get_settings.cache_clear()


@pytest.mark.integration
def test_duplicate_delivery_atomic_chunks_and_provenance(job_factory):
    from sqlalchemy import select

    from rag_api.db import session_scope
    from rag_api.ingestion.service import process_job
    from rag_api.models import Chunk, DocumentVersion, IngestionJob
    job, version = job_factory()
    process_job(job)
    process_job(job)
    with session_scope() as db:
        row = db.get(IngestionJob, job)
        assert row.status == 'preview_ready' and row.attempts == 1
        assert db.get(DocumentVersion, version).status == 'preview_ready'
        chunks = db.scalars(select(Chunk).where(Chunk.version_id == version)).all()
        assert len(chunks) == 1
        assert chunks[0].text == 'Model X-200 power 5 kW.'
        assert chunks[0].heading_path == ['Heading']
        assert chunks[0].location == {'source': 'source.md', 'location': 'line:3'}


@pytest.mark.integration
def test_cancel_permanent_failure_and_transient_retry(job_factory):
    from rag_api.db import session_scope
    from rag_api.ingestion.service import cancel_job, process_job, retry_job
    from rag_api.models import DocumentVersion, IngestionJob
    job, _ = job_factory()
    assert cancel_job(job)['status'] == 'cancelled'
    process_job(job)
    with session_scope() as db:
        assert db.get(IngestionJob, job).attempts == 0
    job, _ = job_factory(data=b'bad zip', suffix='.docx')
    process_job(job)
    with session_scope() as db:
        assert db.get(IngestionJob, job).error_code == 'invalid_document'
    with pytest.raises(ValueError, match='job_not_retryable'):
        retry_job(job)
    job, _ = job_factory(store=False)
    process_job(job)
    with session_scope() as db:
        assert db.get(IngestionJob, job).retryable
    assert retry_job(job)['status'] == 'queued'
    from rag_api.ingestion.storage import put_original
    with session_scope() as db:
        version = db.get(DocumentVersion, db.get(IngestionJob, job).version_id)
        version_id, key = version.id, version.original_key
    put_original(key, b'# Heading\n\nModel X-200 power 5 kW.')
    process_job(job)
    with session_scope() as db:
        row = db.get(IngestionJob, job)
        assert row.status == 'preview_ready' and row.attempts == 2
        assert row.version_id == version_id


@pytest.mark.integration
def test_recovery_requeues_expired_lease_and_real_outbox(job_factory, monkeypatch):
    from celery import Celery
    from kombu import Connection
    from sqlalchemy import select

    from rag_api.db import session_scope
    from rag_api.ingestion.service import dispatch_outbox, process_job, recover_jobs
    from rag_api.ingestion.tasks import celery_app
    from rag_api.models import IngestionJob, OutboxEvent, utcnow
    from rag_api.settings import get_settings
    job, _ = job_factory()
    queue_name = 'recovery-test-' + uuid4().hex
    send_task = celery_app.send_task

    def send_to_recovery_queue(name, *, args, **kwargs):
        if args == [job]:
            kwargs['queue'] = queue_name
        return send_task(name, args=args, **kwargs)

    monkeypatch.setattr(celery_app, 'send_task', send_to_recovery_queue)
    with session_scope() as db:
        row = db.get(IngestionJob, job)
        row.status, row.lease_token = 'parsing', 'expired'
        row.lease_until = utcnow() - timedelta(seconds=1)
        row.attempts = 1
    recover_jobs()
    assert dispatch_outbox() >= 1
    with session_scope() as db:
        assert db.get(IngestionJob, job).status == 'queued'
        assert db.scalar(select(OutboxEvent).where(OutboxEvent.job_id == job)).published_at
    # Real Redis broker contains valid task ID messages (no in-memory transport).
    app = Celery(broker=get_settings().redis_url)
    with Connection(app.conf.broker_url) as connection:
        queue = connection.SimpleQueue(queue_name)
        message = queue.get(block=False)
        assert message.headers['task'] == 'rag.ingestion.process'
        assert message.payload[0][0] == job
        message.ack()
        queue.close()
    process_job(job)
    with session_scope() as db:
        row = db.get(IngestionJob, job)
        assert row.status == 'preview_ready' and row.attempts == 2


@pytest.mark.integration
def test_deleted_document_cannot_finish_and_attempt_budget_is_bounded(job_factory):
    from rag_api.db import session_scope
    from rag_api.ingestion.service import process_job, recover_jobs
    from rag_api.models import Document, DocumentVersion, IngestionJob, utcnow
    job, version = job_factory()
    with session_scope() as db:
        doc = db.get(Document, db.get(DocumentVersion, version).document_id)
        doc.deleted_at = utcnow()
    process_job(job)
    with session_scope() as db:
        assert db.get(IngestionJob, job).status == 'cancelled'
    job, _ = job_factory()
    with session_scope() as db:
        row = db.get(IngestionJob, job)
        row.status, row.attempts = 'chunking', 3
        row.lease_token, row.lease_until = 'crashed', utcnow() - timedelta(seconds=1)
    recover_jobs()
    with session_scope() as db:
        row = db.get(IngestionJob, job)
        assert row.status == 'failed' and row.error_code == 'attempts_exhausted'
        assert not row.retryable


def test_parser_wall_memory_and_cpu_limits_terminate_child():
    from rag_api.ingestion.parser import ParserFailure, parse_isolated
    with pytest.raises(ParserFailure, match='parsing_timeout'):
        parse_isolated(b'hello', 'document.txt', timeout=0)
    with pytest.raises(ParserFailure, match='parsing_memory_limit'):
        parse_isolated(b'hello', 'document.txt', memory_bytes=1)
    with pytest.raises(ParserFailure, match='parsing_cpu_limit'):
        parse_isolated(b'hello', 'document.txt', cpu_seconds=-1)


def test_pdf_memory_recovery_uses_remaining_budget_once(monkeypatch):
    from rag_api.ingestion import parser
    from rag_api.ingestion.structured import STRUCTURED_UPLOAD_PROFILES

    calls = []

    def fail_with_memory_limit(data, name, deadline, cpu_seconds, **options):
        calls.append((deadline, cpu_seconds, options.get('memory_recovery', False)))
        raise parser._MemoryBudgetExceeded(7)

    monkeypatch.setattr(parser, '_parse_once', fail_with_memory_limit)
    renderer, chunker = STRUCTURED_UPLOAD_PROFILES['.pdf']
    with pytest.raises(parser.ParserFailure, match='parsing_memory_limit'):
        parser.parse_isolated(b'pdf', 'mixed.PDF', cpu_seconds=30, parser_version=renderer,
                              chunker_version=chunker)
    assert calls == [(calls[0][0], 30, False), (calls[0][0], 23, True)]


@pytest.mark.integration
def test_concurrent_duplicate_claim_is_single_attempt(job_factory):
    from concurrent.futures import ThreadPoolExecutor

    from rag_api.db import session_scope
    from rag_api.ingestion.service import process_job
    from rag_api.models import IngestionJob
    job, _ = job_factory()
    with ThreadPoolExecutor(max_workers=2) as executor:
        list(executor.map(process_job, [job, job]))
    with session_scope() as db:
        row = db.get(IngestionJob, job)
        assert row.attempts == 1 and row.status == 'preview_ready'


@pytest.mark.integration
@pytest.mark.parametrize('name,expected', [('travel.md', '30天'), ('device.docx', 'ZX-42'),
                                          ('network.pdf', 'VPN')])
def test_supported_format_uses_same_worker_core(job_factory, name, expected):
    from sqlalchemy import select

    from rag_api.db import session_scope
    from rag_api.ingestion.service import process_job
    from rag_api.models import Chunk, IngestionJob
    file = Path('evals/fixtures') / name
    job, version = job_factory(file.read_bytes(), file.suffix)
    process_job(job)
    with session_scope() as db:
        assert db.get(IngestionJob, job).status == 'preview_ready'
        texts = db.scalars(select(Chunk.text).where(Chunk.version_id == version)).all()
        assert expected in '\n'.join(texts)


@pytest.mark.integration
def test_cancel_during_parse_prevents_stale_worker_commit(job_factory):
    from concurrent.futures import ThreadPoolExecutor

    from sqlalchemy import func, select

    from rag_api.db import session_scope
    from rag_api.ingestion.service import cancel_job, process_job
    from rag_api.models import Chunk, DocumentVersion, IngestionJob
    job, version = job_factory()
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(process_job, job)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            with session_scope() as db:
                status = db.get(IngestionJob, job).status
            if status == 'parsing':
                break
            time.sleep(0.01)
        assert status == 'parsing'
        assert cancel_job(job)['status'] == 'cancelled'
        future.result(timeout=15)
    with session_scope() as db:
        assert db.get(IngestionJob, job).status == 'cancelled'
        assert db.get(DocumentVersion, version).status == 'cancelled'
        assert db.scalar(select(func.count()).select_from(Chunk).where(Chunk.version_id == version)) == 0
