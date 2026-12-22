from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import (
    BINARY,
    JSON,
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.mysql import DATETIME, TEXT
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def new_id():
    return str(uuid4())


def utcnow():
    return datetime.now(UTC).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class Entity:
    id: Mapped[str] = mapped_column(String(36, collation='utf8mb4_bin'), primary_key=True, default=new_id)


class Scoped(Entity):
    workspace_id: Mapped[str] = mapped_column(ForeignKey('workspaces.id'), index=True)


class Workspace(Entity, Base):
    __tablename__ = 'workspaces'
    name: Mapped[str] = mapped_column(String(200))


class RequestLog(Base):
    __tablename__ = 'request_logs'
    __table_args__ = (
        Index('ix_request_logs_workspace_time', 'workspace_id', 'started_at', 'trace_id'),
        Index('ix_request_logs_workspace_user_time', 'workspace_id', 'user_id', 'started_at'),
    )

    trace_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    workspace_id: Mapped[str | None] = mapped_column(String(36, collation='utf8mb4_bin'))
    user_id: Mapped[str | None] = mapped_column(String(36, collation='utf8mb4_bin'))
    started_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6))
    method: Mapped[str] = mapped_column(String(8))
    route: Mapped[str] = mapped_column(String(255))
    status_code: Mapped[int]
    duration_ms: Mapped[int]
    error_code: Mapped[str | None] = mapped_column(String(64))
    retrieval: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))


class QuestionConversation(Scoped, Base):
    __tablename__ = 'question_conversations'
    __table_args__ = (Index('ix_question_conversations_owner', 'owner_id', 'kb_id', 'updated_at', 'id'),)
    owner_id: Mapped[str] = mapped_column(ForeignKey('users.id'))
    kb_id: Mapped[str] = mapped_column(ForeignKey('knowledge_bases.id'))
    title: Mapped[str] = mapped_column(String(100), default='')
    updated_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), default=utcnow)
    turn_count: Mapped[int] = mapped_column(Integer, default=0)


class QuestionTurn(Entity, Base):
    __tablename__ = 'question_turns'
    __table_args__ = (UniqueConstraint('conversation_id', 'ordinal', name='uq_question_turn_ordinal'),)
    conversation_id: Mapped[str] = mapped_column(ForeignKey('question_conversations.id', ondelete='CASCADE'))
    ordinal: Mapped[int] = mapped_column(Integer)
    question: Mapped[str] = mapped_column(TEXT)
    answer: Mapped[str | None] = mapped_column(TEXT)
    evidence_ids: Mapped[list[str]] = mapped_column(JSON)
    citations: Mapped[list[dict]] = mapped_column(JSON)
    retrieval: Mapped[dict] = mapped_column(JSON)
    trace_id: Mapped[str] = mapped_column(String(32))


class User(Scoped, Base):
    __tablename__ = 'users'
    __table_args__ = (CheckConstraint("role IN ('admin','maintainer','member','evaluator')", name='ck_user_role'),)
    username: Mapped[str] = mapped_column(String(100, collation='utf8mb4_bin'), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(30), default='member')
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Group(Scoped, Base):
    __tablename__ = 'groups'
    __table_args__ = (UniqueConstraint('workspace_id', 'name'),)
    name: Mapped[str] = mapped_column(String(200))


class GroupMember(Scoped, Base):
    __tablename__ = 'group_members'
    __table_args__ = (UniqueConstraint('group_id', 'user_id'),)
    group_id: Mapped[str] = mapped_column(ForeignKey('groups.id'))
    user_id: Mapped[str] = mapped_column(ForeignKey('users.id'))


class Session(Scoped, Base):
    __tablename__ = 'sessions'
    user_id: Mapped[str] = mapped_column(ForeignKey('users.id'))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    csrf_token: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6))


class KnowledgeBase(Scoped, Base):
    __tablename__ = 'knowledge_bases'
    created_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), default=utcnow)
    embedding_model_id: Mapped[str | None] = mapped_column(ForeignKey('model_profiles.id'))
    rerank_model_id: Mapped[str | None] = mapped_column(ForeignKey('model_profiles.id'))
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default='')
    deleted_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))


class RetrievalProfile(Entity, Base):
    __tablename__ = 'retrieval_profiles'
    semantic_weight: Mapped[float | None] = mapped_column(Float)
    score_threshold: Mapped[float | None] = mapped_column(Float)
    __table_args__ = (UniqueConstraint('kb_id', 'revision', name='uq_retrieval_profile_version'),)
    kb_id: Mapped[str] = mapped_column(ForeignKey('knowledge_bases.id'))
    revision: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(80))
    mode: Mapped[str] = mapped_column(String(12))
    rerank: Mapped[bool] = mapped_column(Boolean)
    limit: Mapped[int] = mapped_column(Integer)
    context_tokens: Mapped[int] = mapped_column(Integer)
    allow_fallback: Mapped[bool] = mapped_column(Boolean)
    max_rounds: Mapped[int] = mapped_column(Integer)


class KBGrant(Scoped, Base):
    __tablename__ = 'kb_grants'
    __table_args__ = (UniqueConstraint('kb_id', 'subject_type', 'subject_id'),
                      CheckConstraint("subject_type IN ('user','group')", name='ck_grant_subject'),
                      CheckConstraint("access IN ('read','maintain')", name='ck_grant_access'))
    kb_id: Mapped[str] = mapped_column(ForeignKey('knowledge_bases.id'))
    subject_type: Mapped[str] = mapped_column(String(10))
    subject_id: Mapped[str] = mapped_column(String(36))
    access: Mapped[str] = mapped_column(String(10))


class Document(Scoped, Base):
    __tablename__ = 'documents'
    published_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))
    kb_id: Mapped[str] = mapped_column(ForeignKey('knowledge_bases.id'))
    filename: Mapped[str] = mapped_column(String(255))
    restricted: Mapped[bool] = mapped_column(Boolean, default=False, server_default='0')
    disabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default='0')
    active_generation_id: Mapped[str | None] = mapped_column(
        ForeignKey('index_generations.id', name='fk_documents_active_generation', use_alter=True))
    deleted_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))


class DocumentGrant(Scoped, Base):
    __tablename__ = 'document_grants'
    __table_args__ = (UniqueConstraint('document_id', 'subject_type', 'subject_id'),)
    document_id: Mapped[str] = mapped_column(ForeignKey('documents.id'))
    subject_type: Mapped[str] = mapped_column(String(10))
    subject_id: Mapped[str] = mapped_column(String(36))


class DocumentVersion(Scoped, Base):
    __tablename__ = 'document_versions'
    __table_args__ = (UniqueConstraint('document_id', 'content_hash', 'parser_version',
                                       'chunker_version', 'dedupe_active', name='uq_version_live_content'),)
    document_id: Mapped[str] = mapped_column(ForeignKey('documents.id'))
    content_hash: Mapped[str] = mapped_column(String(64))
    original_key: Mapped[str] = mapped_column(String(255))
    parser_version: Mapped[str] = mapped_column(String(80), default='p0-parser-v1')
    segment_rules: Mapped[dict | None] = mapped_column(JSON)
    chunker_version: Mapped[str] = mapped_column(String(80), default='structure-cl100k-v1-512-64')
    mode: Mapped[str] = mapped_column(String(20), default='general')
    generation_model_id: Mapped[str | None] = mapped_column(
        ForeignKey('model_profiles.id', name='fk_versions_generation_model', use_alter=True))
    status: Mapped[str] = mapped_column(String(30), default='queued')
    created_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), default=utcnow)
    dedupe_active: Mapped[bool | None] = mapped_column(Boolean, default=True, server_default='1')
    retired_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), index=True)
    cleanup_retry_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))


class Chunk(Scoped, Base):
    __tablename__ = 'chunks'
    __table_args__ = (UniqueConstraint('version_id', 'ordinal'),)
    version_id: Mapped[str] = mapped_column(ForeignKey('document_versions.id'))
    ordinal: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    location: Mapped[dict] = mapped_column(JSON, default=dict)
    heading_path: Mapped[list] = mapped_column(JSON, default=list)
    text_hash: Mapped[str] = mapped_column(String(64))


class ChunkTerm(Base):
    __tablename__ = 'chunk_terms'
    term: Mapped[bytes] = mapped_column(BINARY(32), primary_key=True)
    chunk_id: Mapped[str] = mapped_column(
        ForeignKey('chunks.id', ondelete='CASCADE'), primary_key=True, index=True)


class IngestionJob(Scoped, Base):
    __tablename__ = 'ingestion_jobs'
    version_id: Mapped[str] = mapped_column(ForeignKey('document_versions.id'), unique=True)
    status: Mapped[str] = mapped_column(String(30), default='queued')
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error_code: Mapped[str | None] = mapped_column(String(80))
    review_decision: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    review_locations: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    lease_token: Mapped[str | None] = mapped_column(String(64))
    lease_until: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))
    trace_id: Mapped[str] = mapped_column(String(64), default=new_id)
    retryable: Mapped[bool] = mapped_column(Boolean, default=False)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))


class IndexGeneration(Scoped, Base):
    __tablename__ = 'index_generations'
    version_id: Mapped[str] = mapped_column(ForeignKey('document_versions.id'), index=True)
    profile: Mapped[str] = mapped_column(String(64))
    embedding_model_id: Mapped[str | None] = mapped_column(
        ForeignKey('model_profiles.id', name='fk_indexes_embedding_model', use_alter=True))
    status: Mapped[str] = mapped_column(String(20), default='queued', index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    indexed_chunks: Mapped[int] = mapped_column(Integer, default=0)
    error_code: Mapped[str | None] = mapped_column(String(80))
    lease_token: Mapped[str | None] = mapped_column(String(36))
    lease_until: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))
    dispatched_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))
    retired_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), index=True)
    collection: Mapped[str | None] = mapped_column(String(255))
    qdrant_url: Mapped[str | None] = mapped_column(String(500))
    cleanup_retry_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))


class FirstPublication(Base):
    __tablename__ = 'first_publications'
    document_id: Mapped[str] = mapped_column(ForeignKey('documents.id'), primary_key=True)
    generation_id: Mapped[str | None] = mapped_column(ForeignKey('index_generations.id'))
    target_version_id: Mapped[str | None] = mapped_column(ForeignKey('document_versions.id'))
    expected_generation_id: Mapped[str | None] = mapped_column(ForeignKey('index_generations.id'))
    requested_by: Mapped[str] = mapped_column(ForeignKey('users.id'))
    status: Mapped[str] = mapped_column(String(20), index=True)
    error_code: Mapped[str | None] = mapped_column(String(80))


class ModelProfile(Scoped, Base):
    __tablename__ = 'model_profiles'
    is_current: Mapped[bool] = mapped_column(Boolean, server_default='1')
    is_default: Mapped[bool] = mapped_column(Boolean, server_default='0')
    purpose: Mapped[str] = mapped_column(String(20))
    endpoint: Mapped[str] = mapped_column(String(500))
    model: Mapped[str] = mapped_column(String(255))
    revision: Mapped[str] = mapped_column(String(100))
    display_name: Mapped[str | None] = mapped_column(String(255))
    provider: Mapped[str] = mapped_column(String(24), default='custom', server_default='custom')
    timeout_seconds: Mapped[int | None] = mapped_column(Integer)
    generation_max_tokens: Mapped[int | None] = mapped_column(Integer)
    dimensions: Mapped[int | None] = mapped_column(Integer)
    max_tokens: Mapped[int | None] = mapped_column(Integer)
    credentials: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), default=utcnow)


class OutboxEvent(Scoped, Base):
    __tablename__ = 'outbox_events'
    job_id: Mapped[str] = mapped_column(ForeignKey('ingestion_jobs.id'))
    published_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))
    publish_attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(String(80))


class UploadRequest(Scoped, Base):
    __tablename__ = 'upload_requests'
    __table_args__ = (UniqueConstraint('workspace_id', 'user_id', 'kb_id', 'key'),)
    user_id: Mapped[str] = mapped_column(ForeignKey('users.id'))
    kb_id: Mapped[str] = mapped_column(ForeignKey('knowledge_bases.id'))
    key: Mapped[str] = mapped_column(String(128, collation='utf8mb4_bin'))
    fingerprint: Mapped[str] = mapped_column(String(64))
    document_id: Mapped[str] = mapped_column(ForeignKey('documents.id'))
    version_id: Mapped[str] = mapped_column(ForeignKey('document_versions.id'))
    job_id: Mapped[str] = mapped_column(ForeignKey('ingestion_jobs.id'))


for table in Base.metadata.tables.values():
    table.dialect_options['mysql']['engine'] = 'InnoDB'
    table.dialect_options['mysql']['charset'] = 'utf8mb4'
