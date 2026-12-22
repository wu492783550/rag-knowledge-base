"""Private, per-knowledge-base question history."""
from datetime import UTC, datetime
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select, tuple_

from rag_api.db import session_scope
from rag_api.knowledge import access_level, authorize_kb, knowledge_grants
from rag_api.models import (
    Chunk,
    Document,
    DocumentVersion,
    IndexGeneration,
    KBGrant,
    KnowledgeBase,
    QuestionConversation,
    QuestionTurn,
    utcnow,
)
from rag_api.retrieval.profiles import RetrievalInfo
from rag_api.retrieval.service import active_generations
from rag_api.security import capabilities

CONTEXT_TURNS = 4


class ConversationView(BaseModel):
    id: str
    title: str
    updated_at: datetime


class ConversationTaskView(ConversationView):
    kb_id: str
    kb_name: str


class HistoryCitation(BaseModel):
    number: int
    citation_id: str
    filename: str
    version_id: str


class HistoryCandidate(HistoryCitation):
    score: float


class CandidateRound(BaseModel):
    number: int
    items: list[HistoryCandidate]


class QuestionTurnView(BaseModel):
    id: str
    question: str
    status: Literal['answered', 'no_evidence', 'source_unavailable']
    answer: str | None
    citations: list[HistoryCitation]
    retrieval: RetrievalInfo | None
    candidate_rounds: list[CandidateRound] = []
    trace_id: str


def conversation_view(row):
    return ConversationView(id=row.id, title=row.title, updated_at=row.updated_at.replace(tzinfo=UTC))


def source_key(identifier):
    generation, _, chunk_id = identifier.partition('.')
    if len(generation) != 36 or len(chunk_id) != 36:
        raise HTTPException(404)
    return generation, chunk_id


def source_query(db, principal, kb_id, keys):
    kb = authorize_kb(db, principal, kb_id)
    return (active_generations(db, kb, principal)
            .join(Chunk, Chunk.version_id == DocumentVersion.id)
            .where(Chunk.workspace_id == principal.workspace_id,
                   tuple_(IndexGeneration.id, Chunk.id).in_(keys)))


def visible_keys(db, principal, kb_id, keys):
    if not keys:
        return set()
    return set(db.execute(source_query(db, principal, kb_id, keys)
                          .with_only_columns(IndexGeneration.id, Chunk.id)))


def _conversation_filter(principal, kb_id):
    return (QuestionConversation.workspace_id == principal.workspace_id,
            QuestionConversation.owner_id == principal.id, QuestionConversation.kb_id == kb_id)


def _conversation(db, principal, kb_id, conversation_id, *, lock=False):
    authorize_kb(db, principal, kb_id)
    query = select(QuestionConversation).where(
        QuestionConversation.id == conversation_id, *_conversation_filter(principal, kb_id))
    row = db.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise HTTPException(404)
    return row


def create_conversation(principal, kb_id):
    with session_scope() as db:
        authorize_kb(db, principal, kb_id)
        row = QuestionConversation(workspace_id=principal.workspace_id, owner_id=principal.id, kb_id=kb_id)
        db.add(row)
        db.flush()
        return conversation_view(row)


def list_conversations(principal, kb_id, offset, limit):
    with session_scope() as db:
        authorize_kb(db, principal, kb_id)
        conditions = (*_conversation_filter(principal, kb_id), QuestionConversation.turn_count > 0)
        total = db.scalar(select(func.count()).select_from(QuestionConversation).where(*conditions))
        rows = db.scalars(select(QuestionConversation).where(*conditions)
                          .order_by(QuestionConversation.updated_at.desc(), QuestionConversation.id.desc())
                          .offset(offset).limit(limit))
        return [conversation_view(row) for row in rows], total


def list_conversation_tasks(principal, offset, limit):
    with session_scope() as db:
        allowed = knowledge_grants(principal).where(KBGrant.kb_id == KnowledgeBase.id).exists()
        query = (select(QuestionConversation, KnowledgeBase.name)
                 .join(KnowledgeBase, KnowledgeBase.id == QuestionConversation.kb_id)
                 .where(QuestionConversation.workspace_id == principal.workspace_id,
                        QuestionConversation.owner_id == principal.id, QuestionConversation.turn_count > 0,
                        KnowledgeBase.workspace_id == principal.workspace_id,
                        KnowledgeBase.deleted_at.is_(None), allowed))
        total = db.scalar(select(func.count()).select_from(query.subquery()))
        rows = db.execute(query.order_by(QuestionConversation.updated_at.desc(),
                                         QuestionConversation.id.desc()).offset(offset).limit(limit))
        return [ConversationTaskView(**conversation_view(row).model_dump(),
                                     kb_id=row.kb_id, kb_name=name) for row, name in rows], total


def _turns(db, conversation_id, offset, limit):
    return list(db.scalars(select(QuestionTurn).where(QuestionTurn.conversation_id == conversation_id)
                           .order_by(QuestionTurn.ordinal.desc()).offset(offset).limit(limit)))


def _visible_turns(db, principal, kb_id, turns):
    keys = {source_key(item) for turn in turns for item in turn.evidence_ids}
    visible = visible_keys(db, principal, kb_id, keys)
    return [turn for turn in turns if all(source_key(item) in visible for item in turn.evidence_ids)]


def _candidate_rounds(db, principal, kb_id, turns):
    kb = db.get(KnowledgeBase, kb_id)
    if 'knowledge.maintain' not in capabilities(principal.role) or access_level(db, principal, kb) != 'maintain':
        return {}
    rounds = {row.id: row.retrieval.get('candidate_rounds', []) for row in turns}
    keys = {source_key(candidate['citation_id']) for batches in rounds.values()
            for batch in batches for candidate in batch}
    rows = db.execute(source_query(db, principal, kb_id, keys).with_only_columns(
        IndexGeneration.id, Chunk.id, Document.filename, Chunk.version_id)) if keys else ()
    sources = {f'{generation}.{chunk_id}': (filename, version)
               for generation, chunk_id, filename, version in rows}
    result = {}
    for turn_id, batches in rounds.items():
        result[turn_id] = []
        for round_number, batch in enumerate(batches, 1):
            items = []
            for rank, candidate in enumerate(batch, 1):
                citation_id = candidate['citation_id']
                if citation_id in sources:
                    filename, version_id = sources[citation_id]
                    items.append(HistoryCandidate(number=rank, citation_id=citation_id,
                                                  filename=filename, version_id=version_id,
                                                  score=candidate['score']))
            result[turn_id].append(CandidateRound(number=round_number, items=items))
    return result


def list_turns(principal, kb_id, conversation_id, offset, limit):
    with session_scope() as db:
        conversation = _conversation(db, principal, kb_id, conversation_id)
        turns = _turns(db, conversation_id, offset, limit)
        visible_turns = _visible_turns(db, principal, kb_id, turns)
        visible = {row.id for row in visible_turns}
        candidates = _candidate_rounds(db, principal, kb_id, visible_turns)
        items = []
        for row in turns:
            allowed = row.id in visible
            status = ('answered' if row.citations else 'no_evidence') if allowed else 'source_unavailable'
            items.append(QuestionTurnView(
                id=row.id, question=row.question, status=status,
                answer=row.answer if allowed else None, citations=row.citations if allowed else [],
                retrieval=row.retrieval if allowed else None, trace_id=row.trace_id,
                candidate_rounds=candidates.get(row.id, []),
            ))
        return items, conversation.turn_count


def conversation_context(principal, kb_id, conversation_id):
    with session_scope() as db:
        conversation = _conversation(db, principal, kb_id, conversation_id)
        turns = _turns(db, conversation_id, 0, CONTEXT_TURNS)
        visible = _visible_turns(db, principal, kb_id, turns)
        history = [{'question': row.question, 'answer': row.answer if row.citations else None}
                   for row in reversed(visible)]
        keys = {source_key(item) for row in visible if row.citations for item in row.evidence_ids}
        return conversation.turn_count, history, keys


def save_turn(principal, kb_id, conversation_id, turn_count, *, question, answer, citations,
              evidence_ids, retrieval, trace_id, context_keys):
    with session_scope() as db:
        row = _conversation(db, principal, kb_id, conversation_id, lock=True)
        if row.turn_count != turn_count:
            raise HTTPException(409)
        keys = {source_key(item) for item in evidence_ids} | context_keys
        if visible_keys(db, principal, kb_id, keys) != keys:
            raise HTTPException(404)
        row.turn_count += 1
        if row.turn_count == 1:
            row.title = ' '.join(question.split())[:100]
        row.updated_at = utcnow()
        turn = QuestionTurn(conversation_id=row.id, ordinal=row.turn_count, question=question,
                            answer=answer, citations=citations, evidence_ids=evidence_ids,
                            retrieval=retrieval, trace_id=trace_id)
        db.add(turn)
        db.flush()
        return turn.id
