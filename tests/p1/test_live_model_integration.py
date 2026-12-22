import json
import os
import time
from uuid import uuid4

import pytest


@pytest.mark.integration
def test_live_qa_and_rerank(authenticated, monkeypatch):
    from celery.contrib.testing.worker import start_worker

    from rag_api.ingestion.tasks import celery_app
    from rag_api.settings import RetrievalSettings, get_settings

    config = os.environ.get('RAG_LIVE_QA_RERANK')
    if not config:
        pytest.skip('requires isolated live generation, embedding, and rerank configuration')
    config = json.loads(config)
    settings = RetrievalSettings.model_validate(config['retrieval'])
    settings.collection = f'p1_model_integration_{uuid4().hex}'
    monkeypatch.setattr(get_settings(), 'retrieval', settings)
    clients, users = authenticated
    admin, owner, reader = clients['admin'], clients['maintainer'], clients['reader']

    def checked(response, status=200):
        assert response.status_code == status, response.text
        return response.json()

    for purpose in ('generation', 'rerank'):
        profile = checked(admin.post('/api/v1/model-configs', json=config[purpose] | {'purpose': purpose}), 201)
        assert checked(admin.post(f"/api/v1/model-configs/{profile['id']}/test"))['connected']
    base = '/api/v1/knowledge-bases'
    kb = checked(owner.post(base, json={'name': 'Live model integration'}), 201)['id']
    base = f'{base}/{kb}'
    checked(owner.put(base + '/grants', json={'revision': owner.get(base + '/grants').json()['revision'], 'grants': [
        {'subject_type': 'user', 'subject_id': users['maintainer'].id, 'access': 'maintain'},
        {'subject_type': 'user', 'subject_id': users['reader'].id, 'access': 'read'},
    ]}))
    queue = f'live-model-{uuid4().hex}'

    def wait(path, expected):
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            payload = checked(owner.get(path))
            if payload['status'] in {expected, 'failed', 'cancelled'}:
                assert payload['status'] == expected, payload
                return
            time.sleep(.25)
        pytest.fail(f'timed out waiting for {expected}')

    samples = [
        ('warranty.md', '设备原厂保修期为 24 个月。维修申请需要设备序列号。', 'qa'),
        ('vpn.md', '访问公司内网必须连接 VPN，并使用员工账号。', 'general'),
        ('power.md', '设备额定功率为 5 W。电源接口使用 USB-C。', 'general'),
    ]
    uploaded = []
    try:
        with start_worker(celery_app, perform_ping_check=False, pool='solo', queues=[queue]):
            for filename, text, mode in samples:
                item = checked(owner.post(base + '/documents',
                    files={'file': (filename, text.encode())}, data={'mode': mode},
                    headers={'Idempotency-Key': uuid4().hex}), 202)
                celery_app.send_task('rag.ingestion.process', args=[item['job_id']], queue=queue)
                wait(f"/api/v1/jobs/{item['job_id']}", 'preview_ready')
                version_path = f"/api/v1/versions/{item['version_id']}"
                if mode == 'qa':
                    chunks = checked(owner.get(version_path + '/chunks'))['items']
                    assert len(chunks) == 1
                    pair = chunks[0]['location']['qa']
                    assert pair['question'] and '24' in pair['answer'] and pair['answer'] in text
                generation = checked(owner.post(version_path + '/index-generations'), 202)['id']
                celery_app.send_task('rag.retrieval.build', args=[generation], queue=queue)
                wait(f'/api/v1/index-generations/{generation}', 'ready')
                checked(owner.put(f"/api/v1/documents/{item['document_id']}/publication", json={
                    'generation_id': generation, 'expected_generation_id': None,
                }))
                uploaded.append(item)

        query = {'query': '设备的原厂保修期是多久？', 'mode': 'hybrid', 'limit': 5}
        baseline = checked(reader.post(base + '/search', json=query))
        ranked = checked(reader.post(base + '/search', json=query | {'rerank': True}))
        assert baseline['rerank_status'] == 'skipped' and ranked['rerank_status'] == 'applied'
        assert len(baseline['items']) == len(ranked['items']) == 3
        first = ranked['items'][0]
        assert first['version_id'] == uploaded[0]['version_id'] and '24' in first['text']
        assert reader.get(first['source_url']).content == samples[0][1].encode()

        for mode, rerank in (('keyword', False), ('hybrid', True)):
            profile = checked(owner.post(base + '/retrieval-profiles', json={
                'name': mode, 'mode': mode, 'rerank': rerank, 'allow_fallback': False,
            }), 201)
            question = '设备原厂保修期是多久？'
            saved_search = reader.post(base + '/search', json={
                'query': question, 'profile_id': profile['id'],
            })
            search_info = checked(saved_search)['retrieval']
            answer = reader.post(base + '/questions', json={
                'question': question, 'profile_id': profile['id'],
            })
            assert answer.status_code == 200
            frames = [block.splitlines() for block in answer.text.strip().split('\n\n')]
            events = [(name.removeprefix('event: '), json.loads(data.removeprefix('data: ')))
                      for name, data in frames]
            assert search_info == events[0][1]['retrieval']
            assert search_info['rerank_status'] == ('applied' if rerank else 'skipped')
            assert events[-1][1]['status'] == 'answered'
            assert any(kind == 'token' and '24' in item['text'] for kind, item in events)
            citations = [item for kind, item in events if kind == 'citation']
            assert any('24' in checked(reader.get(base + '/citations/' + item['citation_id']))['chunk']['text']
                       for item in citations)
            for response in (saved_search, answer):
                entry, = checked(admin.get('/api/v1/request-logs', params={
                    'trace_id': response.headers['x-trace-id'],
                }))['items']
                assert entry['retrieval'] == search_info

        checked(owner.put(f"/api/v1/documents/{uploaded[0]['document_id']}/grants", json={'revision': owner.get(f"/api/v1/documents/{uploaded[0]['document_id']}/grants").json()['revision'],
            'restricted': True, 'grants': [],
        }))
        revoked = checked(reader.post(base + '/search', json=query | {'rerank': True}))
        assert revoked['rerank_status'] == 'applied'
        assert len(revoked['items']) == 2
        assert first['version_id'] not in {hit['version_id'] for hit in revoked['items']}
        assert reader.get(first['source_url']).status_code == 404
    finally:
        import httpx

        with httpx.Client(base_url=settings.qdrant_url, trust_env=False) as client:
            client.delete(f'/collections/{settings.collection}')
