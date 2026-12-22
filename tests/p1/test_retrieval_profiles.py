import json

import pytest
from httpx import ConnectTimeout

from rag_api.db import session_scope
from rag_api.models import Chunk, ChunkTerm, Document, DocumentVersion, IndexGeneration
from rag_api.retrieval import service
from rag_api.retrieval.modes import term_keys_v1
from rag_api.settings import RetrievalSettings, get_settings


@pytest.mark.integration
def test_knowledge_base_initial_retrieval_defaults(authenticated):
    owner = authenticated[0]['maintainer']
    bases = '/api/v1/knowledge-bases'
    settings = {'limit': 9, 'max_rounds': 2}
    assert owner.post(bases, json={'name': '无效召回', 'retrieval_defaults': {'limit': 21}}).status_code == 422
    created = owner.post(bases, json={'name': '带检索默认值', 'retrieval_defaults': settings})
    assert created.status_code == 201
    base = f"{bases}/{created.json()['id']}"
    profile, = owner.get(base + '/retrieval-profiles').json()['items']
    assert profile['revision'] == 1
    assert {key: profile[key] for key in settings} == settings
    search = owner.post(base + '/search', json={'query': '资料'}).json()
    assert search['retrieval']['profile_id'] == profile['id']

    empty = owner.post(bases, json={'name': '未配置策略'}).json()
    for target, profile_id in [(base, profile['id']), (f"{bases}/{empty['id']}", None)]:
        search_info = owner.post(target + '/search', json={'query': '资料'}).json()['retrieval']
        answer = owner.post(target + '/questions', json={'question': '资料'})
        start = json.loads(answer.text.splitlines()[1].removeprefix('data: '))
        assert search_info == start['retrieval']
        assert search_info['profile_id'] == profile_id
        assert search_info['mode'] == 'keyword'

    updated = owner.patch(base, json={'name': 'Settings', 'expected_profile_id': profile['id'],
                                      'retrieval_defaults': {'mode': 'hybrid', 'rerank': True}})
    assert updated.status_code == 200
    latest = owner.get(base + '/retrieval-profiles').json()['items'][0]
    assert (latest['mode'], latest['rerank'], latest['limit']) == ('hybrid', True, 9)
    conflict = owner.patch(base, json={'name': 'Stale', 'expected_profile_id': profile['id'],
                                       'retrieval_defaults': {'mode': 'keyword'}})
    assert conflict.status_code == 409
    assert owner.get(base).json()['name'] == 'Settings'


@pytest.mark.integration
def test_library_model_selection(authenticated, monkeypatch):
    from rag_api.security import Principal

    clients, users = authenticated
    admin, owner, reader = (clients[key] for key in ('admin', 'maintainer', 'reader'))
    models = '/api/v1/model-configs'
    options = '/api/v1/knowledge-model-options'
    bases = '/api/v1/knowledge-bases'
    embedding = {'dimensions': 1, 'max_tokens': 256}
    selected = {}
    for purpose in ('embedding', 'rerank'):
        config = dict(purpose=purpose, endpoint='http://localhost/v1', revision='1',
                      **(embedding if purpose == 'embedding' else {}))
        for name in ('default', 'alternate'):
            saved = admin.post(models, json={**config, 'model': name})
            assert saved.status_code == 201
            selected[purpose + '_model_id'] = saved.json()['id']
    assert reader.get(options).status_code == 403
    choices = owner.get(options).json()
    assert len(choices) == 4 and 'endpoint' not in choices[0]
    created = owner.post(bases, json={'name': 'Pinned', **selected})
    assert created.status_code == 201
    kb = created.json()['id']
    base = f'{bases}/{kb}'
    assert reader.get(options, params={'kb_id': kb}).status_code == 404
    assert owner.patch(base, json={'name': 'Renamed'}).json()['embedding_model_id'] == selected['embedding_model_id']
    assert owner.patch(base, json={'name': 'Invalid', 'embedding_model_id': selected['rerank_model_id']}).status_code == 422
    user = users['maintainer']
    principal = Principal(user.id, user.workspace_id, user.username, user.role, '', '')
    adapter = service.KnowledgeRetrieval(principal, kb)
    monkeypatch.setattr(service, 'rerank_candidates', lambda row, query, hits: row.id)
    assert adapter.rerank('q', []) == selected['rerank_model_id']
    monkeypatch.setattr(get_settings(), 'retrieval', RetrievalSettings(
        embedding_url='http://localhost/v1', model='baseline', model_revision='1',
        dimensions=1, qdrant_url='http://localhost', collection='fixture'))
    with session_scope() as db:
        doc = Document(workspace_id=user.workspace_id, kb_id=kb, filename='fixture.txt')
        db.add(doc)
        db.flush()
        version = DocumentVersion(workspace_id=user.workspace_id, document_id=doc.id,
                                  content_hash='b' * 64, original_key='fixture', status='preview_ready')
        db.add(version)
        db.flush()
        version_id = version.id
    response = owner.post(f'/api/v1/versions/{version_id}/index-generations')
    assert response.status_code == 202
    with session_scope() as db:
        assert db.get(IndexGeneration, response.json()['id']).embedding_model_id == selected['embedding_model_id']
    reset = owner.patch(base, json={'name': 'Inherited', 'embedding_model_id': None, 'rerank_model_id': None})
    assert reset.json()['embedding_model_id'] is None
    assert adapter.rerank('q', []) != selected['rerank_model_id']


@pytest.mark.integration
def test_saved_retrieval_versions(authenticated):
    clients, users = authenticated
    owner = clients['maintainer']
    kb = owner.post('/api/v1/knowledge-bases', json={'name': '策略版本'}).json()['id']
    base = f'/api/v1/knowledge-bases/{kb}'
    profiles = base + '/retrieval-profiles'
    proposal = {'name': '检索基线', 'mode': 'keyword'}
    assert clients['reader'].get(profiles).status_code == 404
    first = owner.post(profiles, json=proposal)
    assert first.status_code == 201, first.text
    second = owner.post(profiles, json={**proposal, 'rerank': True}).json()
    assert second['revision'] == first.json()['revision'] + 1
    assert owner.get(profiles).json()['items'][0]['id'] == second['id']
    response = owner.post(base + '/search', json={'query': '资料'})
    assert response.json()['retrieval']['profile_id'] == second['id']
    pinned = {'profile_id': first.json()['id']}
    assert owner.post(base + '/search', json={'query': '资料', 'display_limit': 0, **pinned}).status_code == 422
    assert owner.post(base + '/search', json={'query': '资料', **pinned}).json()['retrieval']['profile_id'] == pinned['profile_id']
    assert pinned['profile_id'] in owner.post(base + '/questions', json={'question': '资料', **pinned}).text
    assert owner.post(base + '/search', json={'query': '资料', 'limit': 3, **pinned}).status_code == 422
    other = owner.post('/api/v1/knowledge-bases', json={'name': '第二库'}).json()['id']
    assert owner.post(base.replace(kb, other) + '/search', json={'query': '资料', **pinned}).status_code == 404
    assert owner.put(base + '/grants', json={'revision': owner.get(base + '/grants').json()['revision'], 'grants': [
        {'subject_type': 'user', 'subject_id': users['maintainer'].id, 'access': 'maintain'},
        {'subject_type': 'user', 'subject_id': users['reader'].id, 'access': 'read'},
    ]}).status_code == 200
    reader = clients['reader']
    assert reader.get(profiles).json()['can_manage'] is False
    assert reader.post(profiles, json=proposal).status_code == 403
    result = reader.post(base + '/search', json={'query': '资料', **pinned})
    assert result.status_code == 200
    trace = result.headers['x-trace-id']
    entry, = clients['admin'].get('/api/v1/request-logs', params={'trace_id': trace}).json()['items']
    assert entry['retrieval'] == result.json()['retrieval']
    assert '资料' not in str(entry)


@pytest.mark.integration
def test_saved_hybrid_can_fall_back_without_returning_restricted_hits(authenticated, monkeypatch):
    clients, users = authenticated
    owner, reader = clients['maintainer'], clients['reader']
    kb = owner.post('/api/v1/knowledge-bases', json={'name': '降级权限'}).json()['id']
    base = f'/api/v1/knowledge-bases/{kb}'
    assert owner.put(base + '/grants', json={'revision': owner.get(base + '/grants').json()['revision'], 'grants': [
        {'subject_type': 'user', 'subject_id': users['maintainer'].id, 'access': 'maintain'},
        {'subject_type': 'user', 'subject_id': users['reader'].id, 'access': 'read'},
    ]}).status_code == 200
    settings = RetrievalSettings(embedding_url='http://localhost/v1', model='test',
                                 model_revision='v1', dimensions=1,
                                 qdrant_url='http://localhost', collection='test')
    monkeypatch.setattr(get_settings(), 'retrieval', settings)
    workspace = users['reader'].workspace_id
    public_text = '检修周期为 30 天'
    with session_scope() as db:
        for restricted, text in ((False, public_text), (True, '检修周期为 90 天')):
            doc = Document(workspace_id=workspace, kb_id=kb, filename=f'{restricted}.md',
                           restricted=restricted)
            db.add(doc)
            db.flush()
            version = DocumentVersion(workspace_id=workspace, document_id=doc.id,
                                      content_hash='a' * 64, original_key='fixture')
            db.add(version)
            db.flush()
            chunk = Chunk(workspace_id=workspace, version_id=version.id, ordinal=1, text=text,
                          text_hash='b' * 64)
            gen = IndexGeneration(workspace_id=workspace, version_id=version.id,
                                  profile=service.fingerprint(settings), status='ready')
            db.add_all([chunk, gen])
            db.flush()
            doc.active_generation_id = gen.id
            db.add_all([ChunkTerm(term=term, chunk_id=chunk.id) for term in term_keys_v1(text)])

    def timeout(_self, _query):
        raise ConnectTimeout('fixture')

    monkeypatch.setattr(service.NativeEmbeddings, 'embed_query', timeout)
    search_input = {'query': '检修周期', 'mode': 'keyword', 'limit': 10}
    full = owner.post(base + '/search', json=search_input).json()
    limited = owner.post(base + '/search', json={**search_input, 'display_limit': 1}).json()
    assert len(full['items']) == 2
    assert limited['items'] == full['items'][:1]
    assert limited['retrieval'] == full['retrieval']
    for allow_fallback in (True, False):
        saved = owner.post(base + '/retrieval-profiles', json={
            'name': '混合检索', 'mode': 'hybrid', 'rerank': True, 'allow_fallback': allow_fallback,
        })
        assert saved.status_code == 201, saved.text
        response = reader.post(base + '/search', json={
            'query': '检修周期', 'profile_id': saved.json()['id'],
        })
        if allow_fallback:
            assert response.status_code == 200, response.text
            payload = response.json()
            assert [item['text'] for item in payload['items']] == [public_text]
            assert payload['retrieval']['execution'] == [
                {'number': 1, 'effective_mode': 'keyword', 'dense': 'unavailable',
                 'keyword': 'applied', 'fusion': False, 'rerank_status': 'unavailable'},
            ]
        else:
            assert response.status_code == 503, response.text
            assert response.json()['error']['code'] == 'embedding_service_unavailable'
