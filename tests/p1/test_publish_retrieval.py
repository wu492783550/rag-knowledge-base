import os
import subprocess
import sys
import time
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest


@pytest.mark.integration
def test_real_index_recovery_publish_and_rollback(authenticated, monkeypatch):
    config = os.environ.get('RAG_TEST_RETRIEVAL')
    if not config:
        pytest.skip('requires real isolated embedding and Qdrant configuration')
    from celery.contrib.testing.worker import start_worker

    from rag_api.db import session_scope
    from rag_api.ingestion.service import process_job
    from rag_api.ingestion.tasks import celery_app
    from rag_api.models import IndexGeneration, utcnow
    from rag_api.retrieval import service
    from rag_api.settings import RetrievalSettings, get_settings
    from rag_core.vector import VectorIndex

    settings = RetrievalSettings.model_validate_json(config)
    settings.collection = f'p1_test_{uuid4().hex}'
    monkeypatch.setattr(get_settings(), 'retrieval', settings)
    monkeypatch.setattr(service, 'BATCH_SIZE', 1)
    client = authenticated[0]['maintainer']
    reader = authenticated[0]['reader']
    kb = client.post('/api/v1/knowledge-bases', json={'name': 'Version test'}).json()['id']
    prefix = f'/api/v1/knowledge-bases/{kb}'
    query = {'query': '住宿报销上限是多少', 'limit': 3}

    def upload(text):
        response = client.post(prefix + '/documents', files={'file': ('travel.md', text.encode())},
                               headers={'Idempotency-Key': uuid4().hex})
        assert response.status_code == 202, response.text
        item = response.json()
        process_job(item['job_id'])
        request = client.post(f"/api/v1/versions/{item['version_id']}/index-generations")
        assert request.status_code == 202, request.text
        return item['version_id'], request.json()['id']

    def publish(generation, previous):
        return client.put(f'/api/v1/documents/{document}/publication', json={
            'generation_id': generation, 'expected_generation_id': previous})

    def run_worker(generation):
        queue = f'index-test-{uuid4().hex}'
        send_task = celery_app.send_task

        def route_test_generation(name, *, args, **kwargs):
            if args == [generation]:
                kwargs['queue'] = queue
            return send_task(name, args=args, **kwargs)

        with monkeypatch.context() as route:
            route.setattr(celery_app, 'send_task', route_test_generation)
            with start_worker(celery_app, perform_ping_check=False, pool='solo', queues=[queue]):
                service.dispatch_indexes()
                deadline = time.monotonic() + 25
                while time.monotonic() < deadline:
                    status = client.get(f'/api/v1/index-generations/{generation}').json()
                    if status['status'] in ('ready', 'failed'):
                        break
                    time.sleep(0.1)
                assert status['status'] == 'ready', status
                return status

    def expect(version, amount):
        response = client.post(prefix + '/search', json=query)
        assert response.status_code == 200, response.text
        hits = response.json()['items']
        assert hits and {hit['version_id'] for hit in hits} == {version}
        hit = next(hit for hit in hits if amount in hit['text'])
        original = client.get(hit['source_url'])
        assert original.status_code == 200 and amount in original.text
        assert reader.get(hit['source_url']).status_code == 404

    try:
        v1, g1 = upload('# 报销制度\n\n（一）住宿报销上限为 500 元。\n\n（二）交通凭票报销。')
        document = client.get(prefix + '/documents').json()['items'][0]['id']
        first = run_worker(g1)
        assert publish(g1, None).status_code == 200
        expect(v1, '500 元')
        v2, g2 = upload('# 报销制度\n\n（一）住宿报销上限为 800 元。\n\n（二）交通凭票报销。')
        expect(v1, '500 元')
        crash_worker = """
import os
import sys
from rag_api.retrieval import service
from rag_api.settings import RetrievalSettings, get_settings
from rag_core.vector import VectorIndex
settings = RetrievalSettings.model_validate_json(os.environ['RAG_TEST_RETRIEVAL'])
settings.collection = sys.argv[2]
get_settings().retrieval = settings
service.BATCH_SIZE = 1
upsert = VectorIndex.upsert
def exit_after_write(self, points):
    upsert(self, points)
    os._exit(77)
VectorIndex.upsert = exit_after_write
service.build_index(sys.argv[1])
"""
        root = Path(__file__).resolve().parents[2]
        env = os.environ | {'PYTHONPATH': os.pathsep.join(
            str(root / path) for path in ('apps/api/src', 'packages/rag_core/src', '.'))}
        child = subprocess.run([sys.executable, '-c', crash_worker, g2, settings.collection],
                               env=env, timeout=60, check=False)
        assert child.returncode == 77
        assert VectorIndex(settings).request('POST', '/points/count', {
            'filter': {'must': [{'key': 'generation_id', 'match': {'value': g2}}]},
            'exact': True,
        })['count'] == 1
        expect(v1, '500 元')
        assert publish(g2, g1).status_code == 409
        with session_scope() as db:
            row = db.get(IndexGeneration, g2)
            assert row.indexed_chunks == 0
            row.lease_until = utcnow() - timedelta(seconds=1)

        with monkeypatch.context() as fault:
            def reject_batch(self, points):
                raise RuntimeError('test failure')
            fault.setattr(VectorIndex, 'upsert', reject_batch)
            service.build_index(g2)
        expect(v1, '500 元')
        assert publish(g2, g1).status_code == 409
        assert client.post(f'/api/v1/index-generations/{g2}/retry').status_code == 202
        second = run_worker(g2)
        assert second['attempts'] == 3 and second['indexed_chunks'] == first['indexed_chunks']
        assert publish(g2, None).status_code == 409
        assert publish(g2, g1).status_code == 200
        expect(v2, '800 元')
        assert publish(g1, g2).status_code == 200
        expect(v1, '500 元')
    finally:
        import httpx
        with httpx.Client(base_url=settings.qdrant_url, trust_env=False) as client:
            client.delete(f'/collections/{settings.collection}')
