"""Knowledge-base questions over the current, authorized publication."""
import json
from typing import Annotated, Literal

import httpx
from anyio import fail_after
from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from starlette.concurrency import run_in_threadpool

from rag_api.db import session_scope
from rag_api.identity import PRIVATE, P
from rag_api.model_config import default_model, model_headers
from rag_api.models import Chunk, Document, IndexGeneration
from rag_api.question_history import (
    ConversationTaskView,
    ConversationView,
    QuestionTurnView,
    conversation_context,
    create_conversation,
    list_conversation_tasks,
    list_conversations,
    list_turns,
    save_turn,
    source_key,
    source_query,
    visible_keys,
)
from rag_api.retrieval.profiles import execute_strategy, run_retrieval
from rag_api.schemas import ChunkSourceView, ChunkView, Page, RetrievalControls
from rag_api.security import current_principal
from rag_api.settings import get_settings
from rag_core.answers import (
    MAX_ROUND_SOURCES,
    PROMPT_VERSION,
    REFLECTION_PROMPT_VERSION,
    REWRITE_PROMPT_VERSION,
    RewrittenQuestion,
    completion_body,
    evidence_budget,
    matching_qa,
    parse_completion,
    query_terms,
    reflection_body,
    reflection_fits,
    rewrite_body,
    select_evidence,
)
from rag_core.vector import EmbeddingInputTooLong

router = APIRouter(prefix='/api/v1/knowledge-bases/{kb_id}')
conversation_router = APIRouter(prefix='/api/v1')


class QuestionInput(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    question: str = Field(min_length=1, max_length=4096)
    mode: Literal['keyword', 'dense', 'hybrid'] | None = None
    profile_id: str | None = Field(default=None, min_length=36, max_length=36)
    conversation_id: str | None = Field(default=None, min_length=36, max_length=36)
    retrieval_overrides: RetrievalControls | None = None

    @model_validator(mode='after')
    def exclusive_profile(self):
        if self.profile_id and self.mode:
            raise ValueError('mode and profile_id are mutually exclusive')
        return self


class QuestionEvidenceCheck(BaseModel):
    model_config = ConfigDict(extra='forbid')
    evidence_ids: list[Annotated[str, Field(min_length=73, max_length=73)]] = Field(
        min_length=1, max_length=2 * MAX_ROUND_SOURCES)


@conversation_router.get('/question-conversations', response_model=Page[ConversationTaskView],
                         operation_id='listQuestionConversationTasks', openapi_extra=PRIVATE)
def get_task_history(principal: P, response: Response, offset: Annotated[int, Query(ge=0)] = 0,
                     limit: Annotated[int, Query(ge=1, le=50)] = 20):
    response.headers['Cache-Control'] = 'no-store'
    items, total = list_conversation_tasks(principal, offset, limit)
    return Page[ConversationTaskView](items=items, total=total, offset=offset, limit=limit)


@router.post('/conversations', status_code=201, response_model=ConversationView,
             operation_id='createQuestionConversation', openapi_extra=PRIVATE)
def create_history(kb_id: str, principal: P, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    return create_conversation(principal, kb_id)


@router.get('/conversations', response_model=Page[ConversationView],
            operation_id='listQuestionConversations', openapi_extra=PRIVATE)
def get_history(kb_id: str, principal: P, response: Response, offset: Annotated[int, Query(ge=0)] = 0,
                limit: Annotated[int, Query(ge=1, le=50)] = 20):
    response.headers['Cache-Control'] = 'no-store'
    items, total = list_conversations(principal, kb_id, offset, limit)
    return Page[ConversationView](items=items, total=total, offset=offset, limit=limit)


@router.get('/conversations/{conversation_id}/turns', response_model=Page[QuestionTurnView],
            operation_id='listQuestionTurns', openapi_extra=PRIVATE)
def get_turns(kb_id: str, conversation_id: str, principal: P, response: Response,
              offset: Annotated[int, Query(ge=0)] = 0, limit: Annotated[int, Query(ge=1, le=50)] = 20):
    response.headers['Cache-Control'] = 'no-store'
    items, total = list_turns(principal, kb_id, conversation_id, offset, limit)
    return Page[QuestionTurnView](items=items, total=total, offset=offset, limit=limit)


def sources(principal, kb_id, keys):
    with session_scope() as db:
        rows = db.execute(source_query(db, principal, kb_id, keys)
                          .with_only_columns(IndexGeneration.id, Chunk, Document.filename))
        result = {(generation, chunk.id): (chunk, filename) for generation, chunk, filename in rows}
        if result.keys() != set(keys):
            raise HTTPException(404)
        return result


def verify_sources(principal, kb_id, keys):
    with session_scope() as db:
        if visible_keys(db, principal, kb_id, keys) != set(keys):
            raise HTTPException(404)


@router.post('/questions/evidence-check', status_code=204, response_class=Response,
             operation_id='checkQuestionEvidence', openapi_extra=PRIVATE)
def check_evidence(kb_id: str, payload: QuestionEvidenceCheck, principal: P):
    verify_sources(principal, kb_id, [source_key(key) for key in payload.evidence_ids])
    return Response(status_code=204, headers={'Cache-Control': 'no-store'})


@router.get('/citations/{citation_id}', response_model=ChunkSourceView,
            operation_id='getQuestionCitation', openapi_extra=PRIVATE)
def get_citation(kb_id: str, citation_id: str, principal: P, response: Response):
    key = source_key(citation_id)
    chunk, filename = sources(principal, kb_id, [key])[key]
    response.headers['Cache-Control'] = 'no-store'
    return ChunkSourceView(filename=filename, chunk=ChunkView.model_validate(chunk))


async def complete(model, body):
    timeout = model.timeout_seconds or 35
    with fail_after(timeout):
        async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
            async with client.stream('POST', model.endpoint + '/chat/completions',
                                     headers=model_headers(model),
                                     json={'model': model.model, **body}) as response:
                response.raise_for_status()
                raw = bytearray()
                async for block in response.aiter_bytes(8192):
                    raw.extend(block)
                    if len(raw) > 131072:
                        raise ValueError('oversized_completion')
    return json.loads(raw)


async def generate_answer(model, question, evidence, allow_follow_up, *, customer_service=False):
    body = completion_body(question, evidence, model.generation_max_tokens, allow_follow_up, customer_service=customer_service)
    return parse_completion(await complete(model, body), {item['id'] for item in evidence})


async def review_answer(model, question, evidence, draft, allow_follow_up, *, customer_service=False):
    body = reflection_body(question, evidence, draft, model.generation_max_tokens, allow_follow_up, customer_service=customer_service)
    if not reflection_fits(body, model.max_tokens):
        raise ValueError('reflection_context_too_large')
    return parse_completion(await complete(model, body), {item['id'] for item in evidence})


def generation_model(principal):
    with session_scope() as db:
        return default_model(db, principal.workspace_id, 'generation')


def event(name, data):
    return f'event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n'


def prepare_round(request, kb_id, keys, question, budget):
    rows = sources(current_principal(request), kb_id, keys)
    passages = {}
    for key in keys:
        chunk, _ = rows[key]
        # QA summaries help rank a chunk, but they are lossy and can omit a
        # nearby table cell or qualification needed by the user's question.
        # Ground generation in the authorized source chunk so retrieval cannot
        # claim a hit while the answer stage sees only the summary.
        passages[key] = chunk.text
    selected = select_evidence(question, passages.items(), budget)
    exact_match = any(faq in item['text'] for key, item in selected for faq in matching_qa(question, passages[key]))
    citations = {}
    for (generation, chunk_id), item in selected:
        chunk, filename = rows[generation, chunk_id]
        citations[item['id']] = {
            'citation_id': f'{generation}.{chunk_id}', 'generation_id': generation,
            'version_id': chunk.version_id, 'chunk_id': chunk_id, 'filename': filename,
            'location': {k: chunk.location[k] for k in ('location', 'rag_source_v1')
                         if k in chunk.location},
        }
    return selected, citations, exact_match


def check_current(request, kb_id, keys):
    current = current_principal(request)
    verify_sources(current, kb_id, keys)
    return current


def prepare_question(kb_id, payload, principal, request, question, strategy=None):
    try:
        if strategy is None:
            hits, initial_info, strategy = run_retrieval(
                principal, kb_id, question, payload, request)
        else:
            # Report the retrieval rounds used to answer this question.
            request.state.retrieval = None
            hits, initial_info = execute_strategy(principal, kb_id, question, strategy, request)
    except EmbeddingInputTooLong as exc:
        raise HTTPException(422) from exc
    except HTTPException:
        raise
    except httpx.HTTPError as exc:
        raise HTTPException(503, detail='provider_unavailable') from exc
    keys = [(item['generation_id'], item['chunk_id']) for item in hits]
    model = generation_model(principal) if keys else None
    if keys:
        if model is None:
            raise HTTPException(503, detail='generation_model_not_configured')
    budget = strategy.context_tokens
    if model is not None:
        budget = evidence_budget(question, budget, model.max_tokens,
                                 model.generation_max_tokens, strategy.max_rounds > 1,
                                 customer_service=kb_id in get_settings().customer_service_kb_ids)
        if not budget:
            raise HTTPException(422, detail='question_context_too_large')

    return hits, initial_info, strategy, model, budget


@router.post('/questions', operation_id='askKnowledgeBase', openapi_extra=PRIVATE,
             response_class=StreamingResponse,
             responses={200: {'content': {'text/event-stream': {'schema': {'type': 'string'}}}}})
async def ask(kb_id: str, payload: QuestionInput, principal: P, request: Request):
    question = payload.question
    turn_count, context_keys = 0, set()
    history = []
    rewritten = False
    if payload.conversation_id:
        turn_count, history, context_keys = await run_in_threadpool(
            conversation_context, principal, kb_id, payload.conversation_id)
    hits, initial_info, strategy, model, budget = await run_in_threadpool(
        prepare_question, kb_id, payload, principal, request, question)
    prepared = None
    if history:
        keys = [(hit['generation_id'], hit['chunk_id']) for hit in hits]
        if keys:
            prepared = await run_in_threadpool(prepare_round, request, kb_id, keys, question, budget)
        if prepared and prepared[2]:
            context_keys = set()
        else:
            rewrite_model = model or await run_in_threadpool(generation_model, principal)
            body = rewrite_body(question, history, rewrite_model.max_tokens) if rewrite_model else None
            if body:
                await run_in_threadpool(check_current, request, kb_id, context_keys)
                try:
                    result = await complete(rewrite_model, body)
                    content = result['choices'][0]['message']['content']
                    expanded = RewrittenQuestion.model_validate_json(content).question
                    rewritten = True
                except Exception as exc:
                    raise HTTPException(503, detail='provider_unavailable') from exc
                principal = await run_in_threadpool(check_current, request, kb_id, context_keys)
                if expanded != question:
                    question = expanded
                    prepared = None
                    hits, initial_info, strategy, model, budget = await run_in_threadpool(
                        prepare_question, kb_id, payload, principal, request, question, strategy)
            else:
                context_keys = set()

    async def events():
        trace = request.state.trace_id
        info = initial_info
        customer_service = kb_id in get_settings().customer_service_kb_ids
        yield event('start', {'schema_version': 1, 'trace_id': trace,
                              'prompt_version': 'customer-answer-v11' if customer_service else PROMPT_VERSION,
                              'reflection_prompt_version': 'customer-reflection-v2' if customer_service else REFLECTION_PROMPT_VERSION,
                              'retrieval': info.model_dump(),
                              **({'rewrite_prompt_version': REWRITE_PROMPT_VERSION} if rewritten else {})})
        try:
            status, usage = 'no_evidence', {}
            frames = []
            sent = {}
            candidate_rounds = [hits]
            candidates = [(hit['generation_id'], hit['chunk_id']) for hit in hits]
            selection_query = question
            text = None
            answer_citations = []
            for round_no in range(1, min(strategy.max_rounds, 2) + 1):
                if not candidates:
                    break
                if round_no == 1 and prepared is not None:
                    selected, citations, _ = prepared
                else:
                    selected, citations, _ = await run_in_threadpool(
                        prepare_round, request, kb_id, candidates, selection_query, budget)
                if not selected:
                    break
                sent.update(dict.fromkeys(key for key, _ in selected))
                await run_in_threadpool(check_current, request, kb_id, set(sent) | context_keys)
                allow_follow_up = round_no == 1 and strategy.max_rounds > 1
                evidence = [item for _, item in selected]
                try:
                    draft, consumed = await generate_answer(model, question, evidence, allow_follow_up,
                                                           customer_service=customer_service)
                    await run_in_threadpool(check_current, request, kb_id, set(sent) | context_keys)
                    answer, review_usage = await review_answer(
                        model, question, evidence, draft, allow_follow_up, customer_service=customer_service)
                except HTTPException:
                    raise
                except Exception:
                    request.state.error_code = 'provider_unavailable'
                    yield event('error', {'code': 'provider_unavailable',
                                          'message': 'Generation service unavailable.', 'trace_id': trace})
                    return
                for stage_usage in (consumed, review_usage):
                    for name, count in (stage_usage or {}).items():
                        usage[name] = usage.get(name, 0) + count
                status = answer.status
                text, numbers = answer.numbered_text()
                if status == 'answered':
                    frames.append(event('token', {'text': text}))
                    for label, number in numbers.items():
                        citation = {**citations[label], 'number': number}
                        answer_citations.append(citation)
                        frames.append(event('citation', citation))
                    break
                follow_up = answer.follow_up_query
                if not allow_follow_up or not follow_up:
                    break
                terms = query_terms(follow_up)
                if not terms or terms == query_terms(question):
                    break
                current = await run_in_threadpool(check_current, request, kb_id, list(sent))
                more, info = await run_in_threadpool(
                    execute_strategy, current, kb_id, follow_up, strategy, request, rounds=2)
                candidate_rounds.append(more)
                new_keys = [(hit['generation_id'], hit['chunk_id']) for hit in more]
                additions = [key for key in new_keys if key not in sent]
                if not additions:
                    break
                # Keep a passage that led to the follow-up, even if the new ranking fills Top-K.
                candidates = list(dict.fromkeys(additions[:1] + [selected[0][0]] + additions[1:]
                                                + candidates))
                selection_query = question + ' ' + follow_up
            if sent:
                await run_in_threadpool(check_current, request, kb_id, set(sent) | context_keys)
            done = {'status': status, 'trace_id': trace, 'usage': usage or None,
                    'retrieval': info.model_dump()}
            if text:
                done['evidence_ids'] = [f'{generation}.{chunk}' for generation, chunk in sent]
            if status == 'no_evidence' and text:
                done['reply'] = text
            if payload.conversation_id:
                author = await run_in_threadpool(current_principal, request)
                # Keep identifiers and order in history. Resolve document metadata on read.
                retrieval = {**done['retrieval'], 'candidate_rounds': [
                    [{'citation_id': f"{hit['generation_id']}.{hit['chunk_id']}", 'score': hit['score']}
                     for hit in batch]
                    for batch in candidate_rounds
                ]}
                history_evidence_ids = done.get('evidence_ids', [])
                if 'reply' in done:
                    history_evidence_ids = list(dict.fromkeys([
                        *history_evidence_ids, *(f'{generation}.{chunk}' for generation, chunk in sorted(context_keys)),
                    ]))
                done['turn_id'] = await run_in_threadpool(
                    save_turn, author, kb_id, payload.conversation_id, turn_count,
                    question=payload.question, answer=text or None, citations=answer_citations,
                    evidence_ids=history_evidence_ids, retrieval=retrieval,
                    trace_id=trace, context_keys=context_keys,
                )
            frames.append(event('done', done))
            yield ''.join(frames)
        except HTTPException as exc:
            code = {401: 'unauthorized', 403: 'forbidden', 404: 'not_found',
                    409: 'conflict', 503: 'provider_unavailable'}.get(exc.status_code, 'internal_error')
            if exc.status_code == 503 and exc.detail == 'embedding_service_unavailable':
                code = 'embedding_service_unavailable'
            request.state.error_code = code
            yield event('error', {'code': code, 'message': 'Request failed.', 'trace_id': trace})
        except (httpx.HTTPError, EmbeddingInputTooLong):
            request.state.error_code = 'provider_unavailable'
            yield event('error', {'code': 'provider_unavailable',
                                  'message': 'Retrieval service unavailable.', 'trace_id': trace})
        except Exception:
            request.state.error_code = 'internal_error'
            yield event('error', {'code': 'internal_error', 'message': 'Request failed.', 'trace_id': trace})

    return StreamingResponse(events(), media_type='text/event-stream',
                             headers={'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no'})
