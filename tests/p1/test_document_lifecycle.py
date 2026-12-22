import os
from datetime import timedelta
from uuid import uuid4

import pytest


@pytest.mark.integration
@pytest.mark.parametrize('revoke', [False, True])
def test_first_publication_finishes_without_a_browser_session(authenticated, monkeypatch, revoke):
    from rag_api.db import session_scope
    from rag_api.ingestion.service import process_job
    from rag_api.models import Document, FirstPublication, IndexGeneration, User
    from rag_api.retrieval.publication import finish_first_publications, prepare_upload_publications
    from rag_api.settings import RetrievalSettings, get_settings

    monkeypatch.setattr(get_settings(), 'retrieval', RetrievalSettings(
        embedding_url='http://127.0.0.1:9000/v1', model='fixture', model_revision='v1',
        dimensions=4, max_tokens=4096, qdrant_url='http://127.0.0.1:56333', collection='p1_publication'))
    clients, users = authenticated
    owner = clients['maintainer']
    kb = owner.post('/api/v1/knowledge-bases', json={'name': 'First publication'}).json()['id']
    base = f'/api/v1/knowledge-bases/{kb}'
    upload = owner.post(base + '/documents', files={'file': ('policy.md', b'# Policy\n\nTerms')},
                        headers={'Idempotency-Key': uuid4().hex}).json()
    document = f"/api/v1/documents/{upload['document_id']}"
    prepare_upload_publications()
    with session_scope() as db:
        assert db.get(FirstPublication, upload['document_id']).generation_id is None
    process_job(upload['job_id'])
    prepare_upload_publications()
    prepare_upload_publications()
    with session_scope() as db:
        generation = db.get(FirstPublication, upload['document_id']).generation_id
        assert db.get(IndexGeneration, generation).version_id == upload['version_id']
    assert owner.get(document + '/publication').json()['version_id'] is None
    assert owner.post('/api/v1/auth/logout').status_code == 204
    with session_scope() as db:
        db.get(IndexGeneration, generation).status = 'ready'
        if revoke:
            db.get(User, users['maintainer'].id).active = False
    finish_first_publications()
    with session_scope() as db:
        assert db.get(Document, upload['document_id']).active_generation_id == (None if revoke else generation)
        publication = db.get(FirstPublication, upload['document_id'])
        assert publication.status == ('failed' if revoke else 'published')
        assert publication.error_code == ('publication_forbidden' if revoke else None)


@pytest.mark.integration
def test_direct_publication_marks_first_request_published(authenticated, monkeypatch):
    from rag_api.db import session_scope
    from rag_api.ingestion.service import process_job
    from rag_api.models import Document, FirstPublication, IndexGeneration
    from rag_api.retrieval.service import configured, fingerprint
    from rag_api.settings import RetrievalSettings, get_settings

    monkeypatch.setattr(get_settings(), 'retrieval', RetrievalSettings(
        embedding_url='http://127.0.0.1:9000/v1', model='fixture', model_revision='v1',
        dimensions=4, max_tokens=4096, qdrant_url='http://127.0.0.1:56333', collection='p1_direct'))
    owner = authenticated[0]['maintainer']
    kb = owner.post('/api/v1/knowledge-bases', json={'name': 'Direct publication'}).json()['id']
    upload = owner.post(f'/api/v1/knowledge-bases/{kb}/documents',
                        files={'file': ('policy.md', b'# Policy\n\nTerms')},
                        headers={'Idempotency-Key': uuid4().hex}).json()
    process_job(upload['job_id'])
    with session_scope() as db:
        document = db.get(Document, upload['document_id'])
        generation = IndexGeneration(
            workspace_id=document.workspace_id,
            version_id=upload['version_id'], profile=fingerprint(configured()),
            collection='p1_direct', qdrant_url='http://127.0.0.1:56333', status='ready',
        )
        db.add(generation)
        db.flush()
        generation_id = generation.id
    response = owner.put(f"/api/v1/documents/{upload['document_id']}/publication",
                         json={'generation_id': generation_id, 'expected_generation_id': None})
    assert response.status_code == 200, response.text
    with session_scope() as db:
        request = db.get(FirstPublication, upload['document_id'])
        assert request.status == 'published' and request.error_code is None


@pytest.mark.integration
def test_document_availability_requires_maintenance(authenticated):
    from rag_api.ingestion.service import process_job

    clients, users = authenticated
    owner, reader = clients['maintainer'], clients['reader']
    kb = owner.post('/api/v1/knowledge-bases', json={'name': 'Availability'}).json()['id']
    base = f'/api/v1/knowledge-bases/{kb}'
    response = owner.put(base + '/grants', json={'revision': owner.get(base + '/grants').json()['revision'], 'grants': [
        {'subject_type': 'user', 'subject_id': users['maintainer'].id, 'access': 'maintain'},
        {'subject_type': 'user', 'subject_id': users['reader'].id, 'access': 'read'},
    ]})
    assert response.status_code == 200, response.text
    uploaded = owner.post(base + '/documents', files={'file': ('policy.md', b'# Policy\n\nTerms')},
                          headers={'Idempotency-Key': uuid4().hex}).json()
    process_job(uploaded['job_id'])
    doc = f"/api/v1/documents/{uploaded['document_id']}"
    version = f"/api/v1/versions/{uploaded['version_id']}"
    assert reader.get(version + '/source').status_code == 200
    availability = doc + '/availability'
    assert reader.put(availability, json={'disabled': True}).status_code == 403
    assert owner.put(availability, json={'disabled': True}).json()['disabled'] is True
    assert reader.get(base + '/documents').json()['items'] == []
    for path in (doc + '/versions', version + '/source', version + '/chunks'):
        assert reader.get(path).status_code == 404
        assert owner.get(path).status_code == 200
    assert owner.put(availability, json={'disabled': False}).json()['disabled'] is False
    assert reader.get(version + '/source').status_code == 200


@pytest.mark.integration
def test_expired_version_cleanup_and_retry(authenticated, monkeypatch):
    from sqlalchemy import select

    from rag_api import retention
    from rag_api.db import session_scope
    from rag_api.ingestion.service import process_job
    from rag_api.ingestion.storage import get_s3_client, put_original
    from rag_api.models import Chunk, DocumentVersion, IndexGeneration, utcnow
    from rag_api.settings import RetrievalSettings, get_settings
    from rag_core.vector import VectorIndex

    config = os.environ.get('RAG_TEST_RETRIEVAL')
    if not config:
        pytest.skip('requires isolated Qdrant configuration')
    settings = RetrievalSettings.model_validate_json(config)
    settings.collection = f'p1_retention_{uuid4().hex}'
    monkeypatch.setattr(get_settings(), 'retrieval', settings)
    index = VectorIndex(settings)
    index.ensure_collection()
    owner = authenticated[0]['maintainer']
    kb = owner.post('/api/v1/knowledge-bases', json={'name': 'Retention'}).json()['id']
    base = f'/api/v1/knowledge-bases/{kb}'
    store = get_s3_client()
    bucket = get_settings().object_store.bucket

    def submit(data):
        response = owner.post(base + '/documents', files={'file': ('rule.md', data)},
                              headers={'Idempotency-Key': uuid4().hex})
        assert response.status_code == 202, response.text
        return response.json()

    def indexed(upload):
        version_id = upload['version_id']
        process_job(upload['job_id'])
        response = owner.post(f'/api/v1/versions/{version_id}/index-generations')
        assert response.status_code == 202, response.text
        generation_id = response.json()['id']
        with session_scope() as db:
            row = db.get(IndexGeneration, generation_id)
            row.status = 'ready'
            workspace = row.workspace_id
        index.upsert([{'id': str(uuid4()), 'vector': [1.0] + [0.0] * (settings.dimensions - 1),
                       'payload': {'workspace_id': workspace, 'generation_id': generation_id}}])
        return generation_id

    try:
        before = submit(b'# Rule\n\nHistorical lodging limit')
        after = submit(b'# Rule\n\nCurrent lodging limit')
        old, active = indexed(before), indexed(after)
        resource = f"/api/v1/documents/{before['document_id']}"

        def publish(generation, previous):
            return owner.put(resource + '/publication', json={
                'generation_id': generation, 'expected_generation_id': previous})

        assert publish(old, None).status_code == 200
        assert publish(active, old).status_code == 200
        retention.purge_expired()
        assert publish(old, active).status_code == 200
        assert publish(active, old).status_code == 200
        query = {'query': 'lodging limit', 'mode': 'keyword'}
        assert owner.post(resource + '/availability').status_code == 405
        assert owner.put(resource + '/availability', json={'disabled': True}).status_code == 200
        assert owner.post(base + '/search', json=query).json()['items'] == []
        assert owner.put(resource + '/availability', json={'disabled': False}).status_code == 200
        assert {hit['version_id'] for hit in owner.post(base + '/search', json=query).json()['items']} == {
            after['version_id'],
        }
        old_url = f"/api/v1/versions/{before['version_id']}/source"
        assert owner.get(old_url).status_code == 200
        with session_scope() as db:
            old_version = db.get(DocumentVersion, before['version_id'])
            old_key = old_version.original_key
            old_version.retired_at = utcnow() - timedelta(days=31)
            active_key = db.get(DocumentVersion, after['version_id']).original_key
        artifact = old_key + '.parsed.test.json'
        put_original(artifact, b'{}')

        def storage_failure(key):
            assert key == old_key
            raise OSError('simulated S3 failure')

        with monkeypatch.context() as failure:
            failure.setattr(retention, 'delete_version_objects', storage_failure)
            retention.purge_expired()
        assert owner.get(old_url).status_code == 404
        assert publish(old, active).status_code == 409
        assert store.head_object(Bucket=bucket, Key=old_key)['ContentLength'] > 0
        assert index.request('POST', '/points/count', {'exact': True})['count'] == 1
        with session_scope() as db:
            version = db.get(DocumentVersion, before['version_id'])
            assert version.status == 'purging'
            version.cleanup_retry_at = utcnow() - timedelta(seconds=1)
        retention.purge_expired()
        retention.purge_expired()
        assert store.list_objects_v2(Bucket=bucket, Prefix=old_key).get('KeyCount', 0) == 0
        assert store.head_object(Bucket=bucket, Key=active_key)['ContentLength'] > 0
        with session_scope() as db:
            assert db.get(DocumentVersion, before['version_id']).status == 'purged'
            assert db.get(IndexGeneration, old).status == 'purged'
            assert db.get(IndexGeneration, active).status == 'ready'
            assert db.scalar(select(Chunk.id).where(Chunk.version_id == before['version_id']).limit(1)) is None
        assert submit(b'# Rule\n\nHistorical lodging limit')['version_id'] != before['version_id']
    finally:
        index.request('DELETE')
