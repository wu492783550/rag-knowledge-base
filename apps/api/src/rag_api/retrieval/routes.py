from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select

from rag_api.db import session_scope
from rag_api.identity import PRIVATE, P
from rag_api.knowledge import authorize_document, authorize_version
from rag_api.models import (
    Document,
    DocumentVersion,
    IndexGeneration,
    ModelProfile,
)
from rag_api.retrieval.profiles import (
    ProfileInput,
    ProfilesView,
    ProfileView,
    RetrievalInfo,
    list_profiles,
    run_retrieval,
    save_profile,
)
from rag_api.retrieval.publication import (
    create_index,
    lock_document_for_publication,
    request_first_publication,
    set_publication,
)
from rag_api.retrieval.service import MAX_ATTEMPTS, configured, fingerprint
from rag_core.vector import EmbeddingInputTooLong

router = APIRouter(prefix='/api/v1')


class GenerationView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    version_id: str
    status: str
    attempts: int
    indexed_chunks: int
    error_code: str | None


class Publication(BaseModel):
    generation_id: str = Field(min_length=36, max_length=36)
    expected_generation_id: str | None = Field(min_length=36, max_length=36)


class PublicationView(BaseModel):
    generation_id: str | None
    version_id: str | None


class FirstPublicationAccepted(BaseModel):
    generation_id: str


class SearchInput(BaseModel):
    query: str = Field(min_length=1, max_length=4096)
    limit: int | None = Field(default=None, ge=1, le=20)
    display_limit: int | None = Field(default=None, ge=1, le=20, description='Maximum results returned after ranking.')
    mode: Literal['dense', 'keyword', 'hybrid'] | None = None
    rerank: bool | None = None
    profile_id: str | None = Field(default=None, min_length=36, max_length=36)

    @model_validator(mode='after')
    def exclusive_profile(self):
        if self.profile_id and any(value is not None for value in (self.mode, self.limit, self.rerank)):
            raise ValueError('profile_id cannot be combined with inline retrieval settings')
        return self


class SearchHit(BaseModel):
    chunk_id: str
    version_id: str
    generation_id: str
    text: str
    score: float
    location: dict
    source_url: str


class SearchView(BaseModel):
    items: list[SearchHit]
    rerank_status: Literal['skipped', 'applied', 'unavailable']
    retrieval: RetrievalInfo


@router.post('/versions/{version_id}/index-generations', status_code=202,
             response_model=GenerationView, operation_id='buildVersionIndex', openapi_extra=PRIVATE)
def create_generation(version_id: str, principal: P):
    with session_scope() as db:
        version = authorize_version(db, principal, version_id, True)
        db.get(Document, version.document_id, with_for_update=True)
        db.get(DocumentVersion, version_id, with_for_update=True, populate_existing=True)
        version = authorize_version(db, principal, version_id, True)
        return GenerationView.model_validate(create_index(db, principal, version))


@router.get('/versions/{version_id}/index-generations', response_model=list[GenerationView],
            operation_id='listIndexGenerations', openapi_extra=PRIVATE)
def list_generations(version_id: str, principal: P):
    with session_scope() as db:
        authorize_version(db, principal, version_id)
        rows = db.scalars(select(IndexGeneration).where(IndexGeneration.version_id == version_id)
                          .order_by(IndexGeneration.id.desc()))
        return [GenerationView.model_validate(row) for row in rows]


def _authorize_generation(db, principal, generation_id, maintain=False):
    row = db.get(IndexGeneration, generation_id, with_for_update=maintain)
    if row is None or row.workspace_id != principal.workspace_id:
        raise HTTPException(404)
    authorize_version(db, principal, row.version_id, maintain)
    return row


@router.get('/index-generations/{generation_id}', response_model=GenerationView,
            operation_id='getIndexGeneration', openapi_extra=PRIVATE)
def get_generation(generation_id: str, principal: P):
    with session_scope() as db:
        return GenerationView.model_validate(_authorize_generation(db, principal, generation_id))


@router.post('/index-generations/{generation_id}/retry', status_code=202,
             response_model=GenerationView, operation_id='retryIndexGeneration', openapi_extra=PRIVATE)
def retry_generation(generation_id: str, principal: P):
    with session_scope() as db:
        row = _authorize_generation(db, principal, generation_id, True)
        model = db.get(ModelProfile, row.embedding_model_id) if row.embedding_model_id else None
        if (row.status != 'failed' or row.attempts >= MAX_ATTEMPTS
                or row.error_code == 'embedding_input_too_long'
                or row.profile != fingerprint(configured(model))):
            raise HTTPException(409)
        row.status, row.error_code, row.dispatched_at = 'queued', None, None
        row.retired_at = None
        return GenerationView.model_validate(row)


@router.get('/documents/{document_id}/publication', response_model=PublicationView,
            operation_id='getDocumentPublication', openapi_extra=PRIVATE)
def get_publication(document_id: str, principal: P):
    with session_scope() as db:
        document = authorize_document(db, principal, document_id)
        row = db.get(IndexGeneration, document.active_generation_id) if document.active_generation_id else None
        return PublicationView(generation_id=row.id if row else None, version_id=row.version_id if row else None)


@router.put('/documents/{document_id}/publication', response_model=PublicationView,
            operation_id='setDocumentPublication', openapi_extra=PRIVATE)
def publish(document_id: str, payload: Publication, principal: P):
    with session_scope() as db:
        document = lock_document_for_publication(db, principal, document_id)
        row = set_publication(db, document, payload.generation_id, payload.expected_generation_id)
        return PublicationView(generation_id=row.id, version_id=row.version_id)


@router.post('/documents/{document_id}/first-publication', status_code=202,
             response_model=FirstPublicationAccepted, operation_id='requestFirstDocumentPublication',
             openapi_extra=PRIVATE)
def first_publication(document_id: str, principal: P):
    with session_scope() as db:
        job = request_first_publication(db, principal, document_id)
        return FirstPublicationAccepted(generation_id=job.generation_id)


@router.get('/knowledge-bases/{kb_id}/retrieval-profiles', response_model=ProfilesView,
            operation_id='listRetrievalProfiles', openapi_extra=PRIVATE)
def get_profiles(kb_id: str, principal: P):
    return list_profiles(principal, kb_id)


@router.post('/knowledge-bases/{kb_id}/retrieval-profiles', response_model=ProfileView,
             status_code=201, operation_id='saveRetrievalProfile', openapi_extra=PRIVATE)
def post_profile(kb_id: str, payload: ProfileInput, principal: P):
    return save_profile(principal, kb_id, payload)


@router.post('/knowledge-bases/{kb_id}/search', response_model=SearchView,
             operation_id='searchKnowledgeBase', openapi_extra=PRIVATE)
def search_knowledge(kb_id: str, payload: SearchInput, principal: P, request: Request):
    if not payload.query.strip():
        raise HTTPException(422)
    try:
        items, info, _ = run_retrieval(principal, kb_id, payload.query, payload, request)
        return SearchView(items=items[:payload.display_limit], rerank_status=info.rerank_status, retrieval=info)
    except HTTPException:
        raise
    except EmbeddingInputTooLong as exc:
        raise HTTPException(422) from exc
    except Exception as exc:
        raise HTTPException(503) from exc
