import os
from uuid import uuid4

import httpx
import pytest


def test_parent_units_keep_parent_preview_and_bound_children():
    from rag_api.retrieval.modes import index_units

    text = '报销标准。' * 300
    units = index_units('parent_child', text, {})
    assert len(units) > 1 and all(0 < len(unit) <= 512 for unit in units)
    assert ''.join(units) == text


def test_hybrid_fusion_combines_rankings():
    from rag_api.retrieval.modes import fuse

    assert fuse(['a', 'b'], ['c', 'b'], 1)[0][0] == 'b'


@pytest.mark.integration
def test_embedding_connection_failure_is_reported_and_traced(authenticated, monkeypatch):
    from rag_api.retrieval import service
    from rag_api.settings import RetrievalSettings

    clients, _ = authenticated
    admin = clients['admin']
    base = '/api/v1/knowledge-bases'
    kb = admin.post(base, json={'name': 'Embedding timeout test'}).json()['id']
    settings = RetrievalSettings(embedding_url='http://127.0.0.1:9001/v1', model='test',
                                 model_revision='test', dimensions=4,
                                 qdrant_url='http://127.0.0.1:6333', collection='embedding_timeout')
    monkeypatch.setattr(service, 'configured', lambda model: settings)
    active = [(str(uuid4()), str(uuid4()), None, service.fingerprint(settings))]
    monkeypatch.setattr(service, '_active', lambda *args: active)

    def timeout(self, query):
        raise httpx.ConnectTimeout('private endpoint')

    monkeypatch.setattr(service.NativeEmbeddings, 'embed_query', timeout)
    path = f'{base}/{kb}/search'
    result = admin.post(path, json={'query': 'test', 'mode': 'hybrid'})
    assert result.status_code == 503
    error = result.json()
    assert error['error']['code'] == 'embedding_service_unavailable'
    assert 'private endpoint' not in result.text
    trace = error['trace_id']
    logs = admin.get('/api/v1/request-logs', params={'trace_id': trace}).json()['items']
    assert logs[0]['error_code'] == error['error']['code']
    assert admin.post(path, json={'query': 'test', 'mode': 'keyword'}).status_code == 200


@pytest.mark.integration
def test_same_session_revocation_blocks_preview_search_download(authenticated):
    from rag_api.ingestion.service import process_job

    clients, users = authenticated
    owner, reader = clients['maintainer'], clients['reader']
    base = '/api/v1/knowledge-bases'
    kb = owner.post(base, json={'name': 'Files'}).json()['id']
    own = {'subject_type': 'user', 'subject_id': users['maintainer'].id, 'access': 'maintain'}
    grant = {'subject_type': 'user', 'subject_id': users['reader'].id, 'access': 'read'}
    assert owner.put(f'{base}/{kb}/grants', json={'revision': owner.get(f'{base}/{kb}/grants').json()['revision'], 'grants': [own, grant]}).status_code == 200
    upload = owner.post(f'{base}/{kb}/documents', files={'file': ('sample.txt', b'Test file')},
                        headers={'Idempotency-Key': 'same-session'})
    assert upload.status_code == 202
    version = upload.json()['version_id']
    document = upload.json()['document_id']
    process_job(upload.json()['job_id'])
    previews = f'/api/v1/versions/{version}/chunks'
    original = f'/api/v1/versions/{version}/source'
    assert reader.get(previews).status_code == reader.get(original).status_code == 200
    chunk = reader.get(previews).json()['items'][0]
    location = f'{base}/{kb}/versions/{version}/chunks/{chunk["id"]}'
    located = reader.get(location)
    assert located.status_code == 200, located.text
    assert located.headers['Cache-Control'] == 'private, no-store'
    assert located.json() == {'filename': 'sample.txt', 'chunk': chunk}
    assert reader.get(location.replace(version, str(uuid4()))).status_code == 404
    assert reader.get(location.replace(chunk['id'], str(uuid4()))).status_code == 404
    other_kb = owner.post(base, json={'name': 'Another library'}).json()['id']
    assert owner.get(location.replace(kb, other_kb)).status_code == 404
    access = f'/api/v1/documents/{document}/grants'
    assert owner.put(access, json={'revision': owner.get(access).json()['revision'], 'restricted': True, 'grants': [grant]}).status_code == 200
    assert reader.get(original).status_code == 200
    stale = owner.get(access).json()
    assert owner.put(access, json={'revision': stale['revision'], 'restricted': True, 'grants': []}).status_code == 200
    assert reader.get(location).status_code == 404
    assert reader.get(previews).status_code == reader.get(original).status_code == 404
    assert reader.get(f'{base}/{kb}/documents').json()['total'] == 0
    assert owner.get(original).status_code == 200
    assert owner.put(access, json=stale).status_code == 409
    assert owner.put(access, json={'revision': owner.get(access).json()['revision'], 'restricted': False, 'grants': []}).status_code == 200
    assert reader.get(location).status_code == 200
    assert reader.get(original).status_code == 200
    assert owner.put(f'{base}/{kb}/grants', json={'revision': owner.get(f'{base}/{kb}/grants').json()['revision'], 'grants': [own]}).status_code == 200
    assert reader.get(previews).status_code == reader.get(original).status_code == 404
    assert reader.post(f'{base}/{kb}/search', json={'query': 'test', 'mode': 'hybrid'}).status_code == 404


@pytest.mark.integration
def test_modes_rebuild_hybrid_and_revoke_with_real_index(authenticated, monkeypatch):
    config = os.environ.get('RAG_TEST_RETRIEVAL')
    if not config:
        pytest.skip('requires real isolated embedding and Qdrant configuration')
    from cryptography.fernet import Fernet
    from pydantic import SecretStr

    from rag_api import model_config
    from rag_api.db import session_scope
    from rag_api.ingestion.service import process_job
    from rag_api.models import ModelProfile
    from rag_api.retrieval.service import build_index
    from rag_api.settings import RetrievalSettings, get_settings

    settings = RetrievalSettings.model_validate_json(config)
    settings.collection = f'p1_modes_{uuid4().hex}'
    monkeypatch.setattr(get_settings(), 'retrieval', settings)
    monkeypatch.setattr(get_settings(), 'model_encryption_key', SecretStr(Fernet.generate_key().decode()))
    clients, users = authenticated
    admin, owner, reader = clients['admin'], clients['maintainer'], clients['reader']

    reranked_documents = []

    def generation_response(row, path, body):
        if path == '/rerank':
            reranked_documents.extend(body['documents'])
            return {'results': [{'index': index, 'relevance_score': index + 1}
                                for index in range(len(body['documents']))]}
        assert row.purpose == 'generation' and path == '/chat/completions'
        assert model_config.secret(row).get_secret_value() == 'test-secret'
        return {'choices': [{'message': {'content':
            '{"question":"住宿报销上限是多少？","answer":"住宿报销上限为 500 元。"}'}}]}

    monkeypatch.setattr(model_config, 'model_request', generation_response)
    profile = admin.post('/api/v1/model-configs', json={
        'purpose': 'generation', 'endpoint': 'http://localhost:9000/v1',
        'model': 'fixture-model', 'revision': 'fixture-v1', 'api_key': 'test-secret',
    })
    assert profile.status_code == 201 and profile.json()['has_api_key']
    assert 'test-secret' not in profile.text
    assert reader.get('/api/v1/model-configs').status_code == 403
    with session_scope() as db:
        assert db.get(ModelProfile, profile.json()['id']).credentials != 'test-secret'
    embedding = admin.post('/api/v1/model-configs', json={
        'purpose': 'embedding', 'endpoint': settings.embedding_url, 'model': settings.model,
        'revision': settings.model_revision, 'dimensions': settings.dimensions,
        'max_tokens': settings.max_tokens,
    })
    assert embedding.status_code == 201
    eid = embedding.json()['id']
    assert admin.post(f'/api/v1/model-configs/{eid}/test').status_code == 200
    base = '/api/v1/knowledge-bases'
    kb = owner.post(base, json={'name': 'Modes'}).json()['id']
    prefix = f'{base}/{kb}'
    own = {'subject_type': 'user', 'subject_id': users['maintainer'].id, 'access': 'maintain'}
    grant = {'subject_type': 'user', 'subject_id': users['reader'].id, 'access': 'read'}
    assert owner.put(prefix + '/grants', json={'revision': owner.get(prefix + '/grants').json()['revision'], 'grants': [own, grant]}).status_code == 200
    query = {'query': '住宿报销上限', 'mode': 'hybrid', 'limit': 5}
    published = {}
    try:
        for mode in ('general', 'parent_child', 'qa'):
            original = ('住宿报销上限为 500 元。' + '其他费用以凭证为准。' * 70).encode()
            response = owner.post(prefix + '/documents',
                                  files={'file': (f'{mode}.txt', original)}, data={'mode': mode},
                                  headers={'Idempotency-Key': mode})
            assert response.status_code == 202, response.text
            item = response.json()
            process_job(item['job_id'])
            preview_url = f"/api/v1/versions/{item['version_id']}/chunks"
            preview = reader.get(preview_url).json()['items']
            assert preview and preview[0]['location']['rag_source_v1']['spans']
            if mode == 'qa':
                assert preview[0]['location']['qa']['answer'] == '住宿报销上限为 500 元。'
            predecessor = None
            for _ in range(2):
                request = owner.post(f"/api/v1/versions/{item['version_id']}/index-generations")
                assert request.status_code == 202, request.text
                generation = request.json()['id']
                build_index(generation)
                state = owner.get(f'/api/v1/index-generations/{generation}').json()
                assert state['status'] == 'ready', state
                if mode == 'parent_child':
                    assert state['indexed_chunks'] > len(preview)
                status = owner.put(f"/api/v1/documents/{item['document_id']}/publication", json={
                    'generation_id': generation, 'expected_generation_id': predecessor,
                })
                assert status.status_code == 200, status.text
                predecessor = generation
            published[item['version_id']] = (predecessor, original, preview_url, item['document_id'])
        search = reader.post(prefix + '/search', json=query)
        assert search.status_code == 200, search.text
        assert {hit['version_id'] for hit in search.json()['items']} == set(published)
        fallback = reader.post(prefix + '/search', json=query | {'rerank': True})
        assert fallback.status_code == 200, fallback.text
        assert fallback.json()['rerank_status'] == 'unavailable'
        assert fallback.json()['items'] == search.json()['items']
        assert not reranked_documents
        rerank = admin.post('/api/v1/model-configs', json={
            'purpose': 'rerank', 'endpoint': 'http://localhost:9000/v1',
            'model': 'fixture-rerank', 'revision': 'fixture-v1',
        })
        assert rerank.status_code == 201
        for hit in search.json()['items']:
            generation, original, _, _ = published[hit['version_id']]
            assert hit['generation_id'] == generation
            assert '500 元' in hit['text'] and reader.get(hit['source_url']).content == original
        urls = [hit['source_url'] for hit in search.json()['items']]
        hidden_version, (_, _, hidden_preview, hidden_document) = next(iter(published.items()))
        assert owner.put(f'/api/v1/documents/{hidden_document}/grants', json={'revision': owner.get(f'/api/v1/documents/{hidden_document}/grants').json()['revision'],
            'restricted': True, 'grants': [],
        }).status_code == 200
        assert reader.get(hidden_preview).status_code == 404
        search = reader.post(prefix + '/search', json=query | {'rerank': True})
        assert search.status_code == 200, search.text
        assert search.json()['rerank_status'] == 'applied'
        assert {hit['version_id'] for hit in search.json()['items']} == set(published) - {hidden_version}
        assert len(reranked_documents) == 2
        assert owner.put(prefix + '/grants', json={'revision': owner.get(prefix + '/grants').json()['revision'], 'grants': [own]}).status_code == 200
        assert reader.post(prefix + '/search', json=query).status_code == 404
        assert reader.get(prefix + '/documents').status_code == 404
        assert all(reader.get(path).status_code == 404 for path in urls)
        assert all(reader.get(path).status_code == 404 for _, _, path, _ in published.values())
    finally:
        with httpx.Client(base_url=settings.qdrant_url, trust_env=False) as client:
            client.delete(f'/collections/{settings.collection}-{eid}')
def test_model_connection_fields_are_validated():
    import pytest
    from pydantic import ValidationError

    from rag_api.model_config import ModelInput

    fields = {'purpose': 'generation', 'model': 'example', 'revision': 'v1',
              'endpoint': 'http://localhost:9000/v1'}
    profile = ModelInput(**fields, display_name=' Local model ', provider='custom',
                         auth_mode='none', timeout_seconds=17, generation_max_tokens=768)
    assert (profile.display_name, profile.provider, profile.auth_mode,
            profile.timeout_seconds, profile.generation_max_tokens) == (
        'Local model', 'custom', 'none', 17, 768)
    with pytest.raises(ValidationError):
        ModelInput(**fields, timeout_seconds=0)
    with pytest.raises(ValidationError):
        ModelInput(**fields, auth_mode='none', api_key='example-key')


@pytest.mark.integration
def test_model_list_keeps_both_embedding_profiles(authenticated):
    clients, _ = authenticated
    admin = clients['admin']
    url = '/api/v1/model-configs'
    fields = {'purpose': 'embedding', 'endpoint': 'http://localhost:9000/v1',
              'dimensions': 1024, 'max_tokens': 4096, 'revision': 'v1'}
    original = admin.post(url, json={**fields, 'model': 'qwen-embedding'})
    added = admin.post(url, json={**fields, 'model': 'other-embedding'})
    assert original.status_code == added.status_code == 201
    listed = admin.get(url)
    assert listed.status_code == 200
    assert [row['id'] for row in listed.json()] == [added.json()['id'], original.json()['id']]
    assert [(row['id'], row['is_default']) for row in listed.json()] == [
        (added.json()['id'], False), (original.json()['id'], True),
    ]
    assert clients['reader'].get(url).status_code == 403
    wrong_purpose = {**fields, 'purpose': 'rerank', 'model': 'other', 'source_config_id': original.json()['id']}
    assert admin.post(url, json=wrong_purpose).status_code == 404

    edited = {**fields, 'model': 'other-embedding', 'source_config_id': added.json()['id'],
              'timeout_seconds': 25, 'display_name': 'other-embedding', 'auth_mode': 'none'}
    saved_again = admin.post(url, json=edited)
    assert saved_again.status_code == 201
    assert saved_again.json()['id'] == added.json()['id']
    assert len(admin.get(url).json()) == 2
    changed = admin.post(url, json={**edited, 'timeout_seconds': 30})
    assert changed.status_code == 201 and changed.json()['id'] != added.json()['id']
    assert changed.json()['is_default'] is False
    rows = admin.get(url).json()
    assert [row['id'] for row in rows if row['is_current']] == [changed.json()['id'], original.json()['id']]
    assert [row['id'] for row in rows if row['is_default']] == [original.json()['id']]
    assert admin.post(url, json=edited).status_code == 409
    switched = admin.post(url, json={**edited, 'source_config_id': changed.json()['id'],
                                     'timeout_seconds': 30, 'make_default': True})
    assert switched.json()['is_default'] and switched.json()['id'] == changed.json()['id']
    assert [row['id'] for row in admin.get(url).json() if row['is_default']] == [changed.json()['id']]

    restored = admin.post(url, json={**edited, 'source_config_id': changed.json()['id']})
    assert restored.status_code == 201
    assert [row['id'] for row in admin.get(url).json()] == [
        restored.json()['id'], changed.json()['id'], original.json()['id'],
    ]


@pytest.mark.integration
@pytest.mark.parametrize(('upstream_status', 'code'), [
    (None, 'model_connection_unreachable'),
    (401, 'model_connection_auth_failed'),
    (404, 'model_connection_not_found'),
    (422, 'model_connection_incompatible'),
])
def test_model_connection_reports_safe_failure(authenticated, monkeypatch, upstream_status, code):
    from rag_api import model_config

    clients, _ = authenticated
    admin = clients['admin']
    saved = admin.post('/api/v1/model-configs', json={
        'purpose': 'rerank', 'endpoint': 'http://localhost:9002/rerank',
        'model': 'fixture-rerank', 'revision': 'fixture-v1',
    })
    assert saved.status_code == 201

    def fail(row, path, body):
        request = httpx.Request('POST', row.endpoint + path)
        if upstream_status is None:
            raise httpx.ConnectError('private provider detail', request=request)
        response = httpx.Response(upstream_status, request=request, text='private provider detail')
        response.raise_for_status()

    monkeypatch.setattr(model_config, 'model_request', fail)
    result = admin.post(f"/api/v1/model-configs/{saved.json()['id']}/test")
    assert result.status_code == 503
    assert result.json()['error']['code'] == code
    assert 'private provider detail' not in result.text
    logs = admin.get('/api/v1/request-logs', params={'trace_id': result.json()['trace_id']}).json()
    assert logs['items'][0]['error_code'] == code


@pytest.mark.parametrize(('endpoint', 'path'), [
    ('http://localhost:9002', '/rerank'),
    ('http://localhost:9002/v1', '/rerank'),
    ('http://localhost:9002/rerank', ''),
])
def test_rerank_accepts_base_and_complete_endpoint(monkeypatch, endpoint, path):
    from types import SimpleNamespace

    from rag_api import model_config

    def request(row, suffix, body):
        assert row.endpoint == endpoint
        assert suffix == path
        assert body['documents'] == ['5 W']
        return {'results': [{'index': 0, 'relevance_score': 0.5}]}

    monkeypatch.setattr(model_config, 'model_request', request)
    assert model_config.rerank_candidates(SimpleNamespace(endpoint=endpoint), '功率', [{'text': '5 W'}]) == [
        {'text': '5 W', 'score': 0.5},
    ]


