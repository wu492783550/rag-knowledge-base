import json

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from rag_api import questions
from rag_api.db import session_scope
from rag_api.main import create_app
from rag_api.models import Chunk, ChunkTerm, Document, DocumentVersion, IndexGeneration, KBGrant
from rag_api.retrieval.modes import term_keys_v1
from rag_core.answers import parse_completion


def claim(text='500 元。', *sources):
    return {'text': text, 'evidence_ids': list(sources)}


def completion(claims=None, status='answered', follow_up=None):
    data = {'status': status, 'claims': [claim('500 元。', '1')] if claims is None else claims}
    if follow_up:
        data['follow_up_query'] = follow_up
    return {'choices': [{'message': {'content': json.dumps(data)}}], 'usage': {'total_tokens': 31}}


@pytest.mark.parametrize('body', [
    completion([claim('第一条', '1'), claim('第二条', '9')]), completion([claim()]),
    completion([claim('重复', '1', '1')]), completion([claim('编造编号[9]', '1')]),
    completion(status='no_evidence'), completion([claim(' ', '1')]), completion([]),
])
def test_invalid_generation_rejected(body):
    with pytest.raises(ValueError):
        parse_completion(body, {'1'})


def stream_events(response):
    assert response.status_code == 200, response.text
    assert response.headers['content-type'].startswith('text/event-stream')
    return [(lines[0][7:], json.loads(lines[1][6:]))
            for block in response.text.strip().split('\n\n') if (lines := block.splitlines())]


@pytest.mark.integration
def test_exact_faq_preserves_original_question_in_existing_conversation(authenticated, monkeypatch):
    clients, users = authenticated
    owner = clients['maintainer']
    kb = owner.post('/api/v1/knowledge-bases', json={'name': '发货手册'}).json()['id']
    base = f'/api/v1/knowledge-bases/{kb}'
    question = '发什么快递？'
    faq = f'Q: {question}\n\nA: 默认使用圆通、中通或韵达。'
    carrier_claim = claim('默认使用圆通、中通或韵达。', '1')
    wid = users['maintainer'].workspace_id
    with session_scope() as db:
        doc = Document(workspace_id=wid, kb_id=kb, filename='发货.md')
        db.add(doc)
        db.flush()
        version = DocumentVersion(workspace_id=wid, document_id=doc.id, content_hash='a' * 64,
                                  original_key='fixture', status='preview_ready')
        db.add(version)
        db.flush()
        chunk = Chunk(workspace_id=wid, version_id=version.id, ordinal=1, text=faq, text_hash='b' * 64)
        generation = IndexGeneration(workspace_id=wid, version_id=version.id, profile='c' * 64, status='ready')
        db.add_all([chunk, generation])
        db.flush()
        doc.active_generation_id = generation.id
        db.add_all([ChunkTerm(term=term, chunk_id=chunk.id) for term in term_keys_v1(faq)])
    assert clients['admin'].post('/api/v1/model-configs', json={
        'purpose': 'generation', 'endpoint': 'http://test.invalid/v1', 'model': 'fixture', 'revision': 'v1',
    }).status_code == 201
    conversation = owner.post(base + '/conversations').json()['id']

    async def provider(_model, body):
        payload = json.loads(body['messages'][-1]['content'])
        if 'history' in payload:
            return {'choices': [{'message': {'content': '{"question":"退货时发什么快递？"}'}}]}
        return completion([carrier_claim] if payload['question'] in (question, '快递') else [],
                          status='answered' if payload['question'] in (question, '快递') else 'no_evidence')

    monkeypatch.setattr(questions, 'complete', provider)
    request = {'conversation_id': conversation}
    assert stream_events(owner.post(base + '/questions', json={**request, 'question': '快递'}))[-1][1]['status'] == 'answered'
    events = stream_events(owner.post(base + '/questions', json={**request, 'question': question}))
    assert events[-1][1]['status'] == 'answered'
    assert events[1][1]['text'] == '默认使用圆通、中通或韵达。 [1]'


@pytest.mark.integration
def test_question_api_uses_current_publication_and_grants(authenticated, monkeypatch):
    clients, users = authenticated
    owner = clients['maintainer']
    reader = clients['reader']
    kb_id = owner.post('/api/v1/knowledge-bases', json={'name': '住宿标准'}).json()['id']
    base = f'/api/v1/knowledge-bases/{kb_id}'
    url = base + '/questions'
    question = {'question': '住宿'}
    assert TestClient(create_app()).post(url, json=question).status_code == 401
    assert reader.post(url, json=question).status_code == 404
    assert owner.post(url, headers={'X-CSRF-Token': ''}, json=question).status_code == 403
    assert owner.post(url, json={'question': ' '}).status_code == 422
    wid = users['reader'].workspace_id
    text = '住宿上限为 500 元。'
    with session_scope() as db:
        db.add(KBGrant(workspace_id=wid, subject_id=users['reader'].id, subject_type='user',
                       kb_id=kb_id, access='read'))
        doc = Document(workspace_id=wid, kb_id=kb_id, filename='差旅.md')
        db.add(doc)
        db.flush()
        version = DocumentVersion(workspace_id=wid, document_id=doc.id,
                                  content_hash='a' * 64, original_key='fixture')
        db.add(version)
        db.flush()
        chunk = Chunk(workspace_id=wid, version_id=version.id, ordinal=1, text=text,
                      text_hash='b' * 64, location={'location': 'line:4'})
        gen = IndexGeneration(workspace_id=wid, version_id=version.id, profile='c' * 64, status='ready')
        db.add_all([chunk, gen])
        db.flush()
        doc.active_generation_id = gen.id
        db.add_all([ChunkTerm(term=term, chunk_id=chunk.id) for term in term_keys_v1(text)])
    empty = stream_events(reader.post(url, json={'question': '无关'}))
    assert [name for name, _ in empty] == ['start', 'done']
    assert empty[-1][1]['status'] == 'no_evidence'
    missing_model = reader.post(url, json=question)
    assert missing_model.status_code == 503
    assert missing_model.json()['error']['code'] == 'generation_model_not_configured'
    response = clients['admin'].post('/api/v1/model-configs', json={
        'purpose': 'generation', 'endpoint': 'http://test.invalid/v1', 'model': 'fixture',
        'revision': 'v1', 'generation_max_tokens': 900,
    })
    assert response.status_code == 201
    calls = []
    output = completion()
    review_output = None
    disable_during_generation = False
    disable_during_review = False

    def provider(request):
        body = json.loads(request.content)
        calls.append(body)
        payload = json.loads(body['messages'][-1]['content'])
        reviewing = 'draft' in payload
        if (reviewing and disable_during_review) or (not reviewing and disable_during_generation):
            with session_scope() as db:
                db.get(Document, doc.id).disabled = True
        if reviewing:
            return httpx.Response(200, json=review_output if review_output is not None else {
                'choices': [{'message': {'content': json.dumps(payload['draft'])}}],
                'usage': {'total_tokens': 31},
            })
        return httpx.Response(200, json=output() if callable(output) else output)

    async_client = httpx.AsyncClient
    monkeypatch.setattr(questions.httpx, 'AsyncClient', lambda **kw: async_client(
        **kw, transport=httpx.MockTransport(provider)))
    output = completion([claim('800 元。', '1')])
    review_output = completion()
    response = reader.post(url, json=question)
    events = stream_events(response)
    assert [name for name, _ in events] == ['start', 'token', 'citation', 'done']
    retrieval = events[0][1]['retrieval']
    assert retrieval['effective_mode'] == 'keyword' and retrieval['rounds'] == 1
    assert events[1][1]['text'] == '500 元。 [1]'
    assert events[0][1]['reflection_prompt_version'] == 'knowledge-reflection-v1'
    assert events[-1][1] == {'status': 'answered', 'usage': {'total_tokens': 62},
                             'evidence_ids': [f'{gen.id}.{chunk.id}'],
                             'retrieval': retrieval,
                             'trace_id': response.headers['x-trace-id']}
    prompt = calls[-1]
    assert prompt['model'] == 'fixture' and prompt['max_tokens'] == 900
    reflection_input = json.loads(prompt['messages'][-1]['content'])
    assert reflection_input['evidence'] == [{'id': '1', 'text': text}]
    assert reflection_input['draft']['claims'][0]['text'] == '800 元。'
    output = completion()
    review_output = completion([claim('错误引用', 'unknown')])
    rejected_review = stream_events(reader.post(url, json=question))
    assert [name for name, _ in rejected_review] == ['start', 'error']
    assert rejected_review[-1][1]['code'] == 'provider_unavailable'
    review_output = None
    citation = events[2][1]
    source = base + '/citations/' + citation['citation_id']
    assert reader.get(source).json()['chunk']['text'] == text
    assert reader.get(source).headers['cache-control'] == 'no-store'
    other_kb = owner.post('/api/v1/knowledge-bases', json={'name': '其他制度'}).json()['id']
    assert owner.get(source.replace(kb_id, other_kb)).status_code == 404
    conversations = base + '/conversations'
    created = reader.post(conversations)
    assert created.status_code == 201
    conversation_id = created.json()['id']
    history = f'{conversations}/{conversation_id}/turns'
    assert owner.get(history).status_code == 404
    assert reader.get(history.replace(kb_id, other_kb)).status_code == 404
    assert owner.post(url, json={**question, 'conversation_id': conversation_id}).status_code == 404
    assert reader.post(conversations, headers={'X-CSRF-Token': ''}).status_code == 403
    assert reader.get(conversations).json()['total'] == 0
    conversation = {**question, 'conversation_id': conversation_id}
    first = stream_events(reader.post(url, json=conversation))
    assert first[-1][1]['turn_id']
    assert reader.get(conversations).json()['items'][0]['title'] == '住宿'
    assert owner.get(conversations).json()['total'] == 0
    task_path = '/api/v1/question-conversations'
    tasks = reader.get(task_path).json()
    assert tasks['total'] == 1
    assert (tasks['items'][0]['id'], tasks['items'][0]['kb_id'], tasks['items'][0]['kb_name']) == (
        conversation_id, kb_id, '住宿标准',
    )
    assert owner.get(task_path).json()['total'] == 0
    assert TestClient(create_app()).get(task_path).status_code == 401
    rewrites = {'choices': [{'message': {'content': json.dumps({'question': '住宿上限'})}}]}
    replies = iter([rewrites, completion()])
    output = replies.__next__
    second = stream_events(reader.post(url, json={**conversation, 'question': '那上限呢？'}))
    assert second[-1][1]['status'] == 'answered'
    assert second[0][1]['rewrite_prompt_version'] == 'question-rewrite-v3'
    assert '500 元' in json.loads(calls[-3]['messages'][-1]['content'])['history'][0]['answer']
    assert json.loads(calls[-1]['messages'][-1]['content'])['question'] == '住宿上限'
    saved = reader.get(history)
    assert saved.headers['cache-control'] == 'no-store'
    assert [row['question'] for row in saved.json()['items']] == ['那上限呢？', '住宿']
    assert saved.json()['total'] == 2
    assert saved.json()['items'][0]['citations'][0]['citation_id'] == citation['citation_id']
    assert saved.json()['items'][0]['candidate_rounds'] == []
    assert reader.get(history, params={'offset': 1, 'limit': 1}).json()['items'][0]['id'] == first[-1][1]['turn_id']
    assert reader.post(conversations).json()['id'] != conversation_id
    with session_scope() as db:
        grant = db.scalar(select(KBGrant).where(KBGrant.kb_id == kb_id,
                                               KBGrant.subject_id == users['reader'].id))
        db.delete(grant)
    assert reader.get(task_path).json()['total'] == 0
    assert reader.get(history).status_code == 404
    with session_scope() as db:
        db.add(KBGrant(workspace_id=wid, subject_id=users['reader'].id, subject_type='user',
                       kb_id=kb_id, access='read'))
    output = completion([claim('已知结论', '1'), claim('错误结论', 'unknown')])
    events = stream_events(reader.post(url, json=question))
    assert [name for name, _ in events] == ['start', 'error']
    assert events[-1][1]['code'] == 'provider_unavailable'
    trace = events[-1][1]['trace_id']
    logs = clients['admin'].get('/api/v1/request-logs', params={'trace_id': trace}).json()['items']
    assert len(logs) == 1 and logs[0]['error_code'] == 'provider_unavailable'
    assert logs[0]['route'] == '/api/v1/knowledge-bases/{kb_id}/questions'
    output = completion([], status='no_evidence')
    assert stream_events(reader.post(url, json=question))[-1][1]['status'] == 'no_evidence'
    follow_up_conversation = reader.post(conversations).json()['id']
    reply = '我这边暂时无法确认这一项。'
    output = {'choices': [{'message': {'content': json.dumps({
        'status': 'no_evidence', 'claims': [], 'missing_information': reply,
    })}}]}
    events = stream_events(reader.post(url, json={**question, 'conversation_id': follow_up_conversation}))
    assert [name for name, _ in events] == ['start', 'done']
    assert events[-1][1]['status'] == 'no_evidence' and events[-1][1]['reply'] == reply
    reply_history = f'{conversations}/{follow_up_conversation}/turns'
    [saved_reply] = reader.get(reply_history).json()['items']
    assert saved_reply['status'] == 'no_evidence' and saved_reply['answer'] == reply and not saved_reply['citations']
    # A second matching publication stays visible. Cite only that passage in the
    # generated answer, then revoke the uncited passage while the model runs.
    with session_scope() as db:
        extra_doc = Document(workspace_id=wid, kb_id=kb_id, filename=doc.filename)
        db.add(extra_doc)
        db.flush()
        extra_version = DocumentVersion(workspace_id=wid, document_id=extra_doc.id,
                                        content_hash='c' * 64, original_key='extra')
        db.add(extra_version)
        db.flush()
        extra_chunk = Chunk(workspace_id=wid, version_id=extra_version.id, ordinal=1,
                            text='住宿补充说明', text_hash='d' * 64)
        extra_gen = IndexGeneration(workspace_id=wid, version_id=extra_version.id,
                                    profile='c' * 64, status='ready')
        db.add_all([extra_chunk, extra_gen])
        db.flush()
        extra_doc.active_generation_id = extra_gen.id
        db.add_all([ChunkTerm(term=term, chunk_id=extra_chunk.id)
                    for term in term_keys_v1(extra_chunk.text)])
    first_id, extra_id = ('2', '1') if extra_chunk.id < chunk.id else ('1', '2')
    output = completion([claim('补充说明。', extra_id), claim('500 元。', first_id, extra_id)])
    events = stream_events(reader.post(url, json=question))
    assert [name for name, _ in events] == ['start', 'token', 'citation', 'citation', 'done']
    assert events[1][1]['text'] == '补充说明。 [1]\n500 元。 [2][1]'
    assert [(data['number'], data['chunk_id'], data['filename']) for name, data in events
            if name == 'citation'] == [(1, extra_chunk.id, doc.filename), (2, chunk.id, doc.filename)]
    output = completion([claim('补充说明。', extra_id)])
    events = stream_events(reader.post(url, json=question))
    evidence = {'evidence_ids': events[-1][1]['evidence_ids']}
    assert [data['chunk_id'] for name, data in events if name == 'citation'] == [extra_chunk.id]
    assert set(evidence['evidence_ids']) == {f'{gen.id}.{chunk.id}', f'{extra_gen.id}.{extra_chunk.id}'}
    verify = url + '/evidence-check'
    verified = reader.post(verify, json=evidence)
    assert verified.status_code == 204 and not verified.content
    two_rounds = evidence['evidence_ids'] * 20
    assert reader.post(verify, json={'evidence_ids': two_rounds}).status_code == 204
    assert reader.post(verify, json={'evidence_ids': two_rounds + two_rounds[:1]}).status_code == 422
    assert owner.post(verify.replace(kb_id, other_kb), json=evidence).status_code == 404
    with session_scope() as db:
        annex_ids = []
        for ordinal in range(2, 7):
            annex = Chunk(workspace_id=wid, version_id=extra_version.id, ordinal=ordinal,
                          text=f'附录第 {ordinal} 页', text_hash=str(ordinal) * 64)
            db.add(annex)
            db.flush()
            db.add_all([ChunkTerm(term=term, chunk_id=annex.id) for term in term_keys_v1(annex.text)])
            annex_ids.append(annex.id)
    profile = owner.post(base + '/retrieval-profiles', json={
        'name': '补充检索', 'mode': 'keyword', 'max_rounds': 2}).json()['id']
    iterative = {'question': '500', 'profile_id': profile}
    assert reader.post(url, json={**iterative, 'mode': 'keyword'}).status_code == 422
    assert reader.post(url, json={**iterative, 'retrieval_overrides': {'max_rounds': 3}}).status_code == 422
    owner_conversation = owner.post(conversations).json()['id']
    owner_history = f'{conversations}/{owner_conversation}/turns'
    output = completion([], 'no_evidence', '附录')
    events = stream_events(owner.post(url, json={
        **iterative, 'conversation_id': owner_conversation,
        'retrieval_overrides': {'limit': 3, 'max_rounds': 1},
    }))
    assert events[-1][1]['retrieval']['profile_id'] == profile
    assert events[-1][1]['retrieval']['limit'] == 3
    assert events[-1][1]['retrieval']['max_rounds'] == events[-1][1]['retrieval']['rounds'] == 1
    candidate_round, = owner.get(owner_history).json()['items'][0]['candidate_rounds']
    candidate, = candidate_round['items']
    assert candidate_round['number'] == candidate['number'] == 1
    assert candidate['citation_id'] == citation['citation_id']
    assert candidate['filename'] == doc.filename
    assert 'candidate_rounds' not in events[-1][1]['retrieval']
    with session_scope() as db:
        db.get(Document, doc.id).disabled = True
    assert owner.get(owner_history).json()['items'][0]['candidate_rounds'][0]['items'] == []
    with session_scope() as db:
        db.get(Document, doc.id).disabled = False
    output = completion([], 'no_evidence', '500？')
    events = stream_events(reader.post(url, json=iterative))
    assert events[-1][1]['retrieval']['rounds'] == 1
    replies = iter([completion([], 'no_evidence', '附录'), completion([claim('附录。', '1')])])

    def next_reply():
        return next(replies)

    output = next_reply
    events = stream_events(reader.post(url, json=iterative))
    assert events[-1][1]['status'] == 'answered'
    assert events[-1][1]['retrieval']['rounds'] == 2
    assert events[-1][1]['usage']['total_tokens'] == 124
    all_sent = events[-1][1]['evidence_ids']
    assert set(all_sent) == {f'{gen.id}.{chunk.id}', *(f'{extra_gen.id}.{cid}' for cid in annex_ids)}
    assert reader.post(verify, json={'evidence_ids': all_sent}).status_code == 204
    assert [data['chunk_id'] for name, data in events if name == 'citation'] == [min(annex_ids)]
    round_two = json.loads(calls[-1]['messages'][-1]['content'])['evidence']
    assert len(round_two) == 6
    assert any(item['text'] == text for item in round_two)
    assert sum('附录' in item['text'] for item in round_two) == 5
    replies = iter([completion([], 'no_evidence', '补充'), completion([], 'no_evidence', '住宿')])
    events = stream_events(reader.post(url, json=iterative))
    assert events[-1][1]['status'] == 'no_evidence' and events[-1][1]['retrieval']['rounds'] == 2
    def revoke_first_round_only():
        sent_now = json.loads(calls[-1]['messages'][-1]['content'])['evidence']
        if sent_now[0]['text'] == text:
            return completion([], 'no_evidence', '附录')
        with session_scope() as db:
            db.get(Document, doc.id).disabled = True
        return completion([claim('附录。', '1')])

    output = revoke_first_round_only
    events = stream_events(reader.post(url, json=iterative))
    assert [name for name, _ in events] == ['start', 'error']
    assert events[-1][1]['code'] == 'not_found'
    with session_scope() as db:
        db.get(Document, doc.id).disabled = False
    output = completion([claim('补充说明。', extra_id)])
    disable_during_generation = True
    call_count = len(calls)
    events = stream_events(reader.post(url, json=question))
    assert len(calls) == call_count + 1
    supplied = json.loads(calls[-1]['messages'][-1]['content'])['evidence']
    assert len(supplied) == 2
    assert supplied[0 if extra_chunk.id < chunk.id else 1]['text'] == extra_chunk.text
    assert [name for name, _ in events] == ['start', 'error']
    assert events[-1][1]['code'] == 'not_found'
    with session_scope() as db:
        db.get(Document, doc.id).disabled = False
    disable_during_generation = False
    disable_during_review = True
    call_count = len(calls)
    events = stream_events(reader.post(url, json=question))
    assert len(calls) == call_count + 2
    assert [name for name, _ in events] == ['start', 'error']
    assert events[-1][1]['code'] == 'not_found'
    assert reader.post(verify, json=evidence).status_code == 404
    assert reader.post(verify, json={'evidence_ids': [f'{extra_gen.id}.{extra_chunk.id}']}).status_code == 204
    assert reader.get(source).status_code == owner.get(source).status_code == 404
    with session_scope() as db:
        document = db.get(Document, doc.id)
        document.disabled = False
        document.restricted = True
    assert reader.get(source).status_code == 404
    assert owner.get(source).status_code == 200
    hidden = reader.get(history).json()['items']
    assert len(hidden) == 2
    assert all(row['status'] == 'source_unavailable' and row['answer'] is None and not row['citations']
               for row in hidden)
    [hidden_reply] = reader.get(reply_history).json()['items']
    assert hidden_reply['status'] == 'source_unavailable' and hidden_reply['answer'] is None
    number_of_calls = len(calls)
    no_history = stream_events(reader.post(url, json={**conversation, 'question': '那能不能呢？'}))
    assert no_history[-1][1]['status'] == 'no_evidence'
    assert len(calls) == number_of_calls
    with session_scope() as db:
        db.get(Document, doc.id).active_generation_id = None
    assert owner.get(source).status_code == 404
