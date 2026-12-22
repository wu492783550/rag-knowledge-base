import hashlib
from datetime import UTC
from pathlib import PurePath
from typing import Annotated, Literal
from uuid import uuid4

from botocore.exceptions import ClientError
from fastapi import APIRouter, File, Form, Header, HTTPException, Request, Response, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import ValidationError
from sqlalchemy import case, delete, false, func, or_, select, true, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased

from rag_api import schemas as s
from rag_api.access_revision import check_revision, revision
from rag_api.db import session_scope
from rag_api.identity import PRIVATE, Limit, Offset, P
from rag_api.ingestion.presentation_review import read_review_image, read_review_items
from rag_api.ingestion.structured import (
    STRUCTURED_PROFILE,
    STRUCTURED_UPLOAD_PROFILES,
    UPLOAD_FORMATS,
)
from rag_api.model_config import default_model
from rag_api.models import (
    Chunk,
    Document,
    DocumentGrant,
    DocumentVersion,
    FirstPublication,
    Group,
    GroupMember,
    IndexGeneration,
    IngestionJob,
    KBGrant,
    KnowledgeBase,
    ModelProfile,
    OutboxEvent,
    RetrievalProfile,
    UploadRequest,
    User,
    utcnow,
)
from rag_api.security import capabilities, require_feature
from rag_api.settings import get_settings

router = APIRouter(prefix='/api/v1')


def knowledge_grants(principal):
    groups = select(GroupMember.group_id).where(GroupMember.user_id == principal.id,
                       GroupMember.workspace_id == principal.workspace_id)
    return select(KBGrant.access).where(
        KBGrant.workspace_id == principal.workspace_id,
        or_((KBGrant.subject_type == 'user') & (KBGrant.subject_id == principal.id),
            (KBGrant.subject_type == 'group') & KBGrant.subject_id.in_(groups)))


def access_level(db, principal, kb):
    if kb is None or kb.workspace_id != principal.workspace_id or kb.deleted_at:
        return None
    grants = list(db.scalars(knowledge_grants(principal).where(KBGrant.kb_id == kb.id)))
    return 'maintain' if 'maintain' in grants else ('read' if grants else None)


def authorize_kb(db, principal, kb_id, maintain=False):
    kb = db.get(KnowledgeBase, kb_id)
    level = access_level(db, principal, kb)
    if not level:
        raise HTTPException(404)
    if maintain:
        require_feature(principal, 'knowledge.maintain')
        if level != 'maintain':
            raise HTTPException(403)
    return kb


def authorize_document(db, principal, document_id, maintain=False):
    doc = db.get(Document, document_id)
    if not doc or doc.deleted_at or doc.workspace_id != principal.workspace_id:
        raise HTTPException(404)
    kb = authorize_kb(db, principal, doc.kb_id, maintain)
    allowed = visible_document_filter(principal, access_level(db, principal, kb))
    if db.scalar(select(Document.id).where(Document.id == doc.id, allowed)) is None:
        raise HTTPException(404)
    return doc


def visible_document_filter(principal, kb_access):
    if kb_access is None:
        return false()
    if kb_access == 'maintain':
        return true() if 'knowledge.maintain' in capabilities(principal.role) else Document.disabled.is_(False)
    group_ids = select(GroupMember.group_id).where(
        GroupMember.workspace_id == principal.workspace_id, GroupMember.user_id == principal.id)
    grants = select(DocumentGrant.id).where(
        DocumentGrant.document_id == Document.id,
        DocumentGrant.workspace_id == principal.workspace_id,
        or_((DocumentGrant.subject_type == 'user') & (DocumentGrant.subject_id == principal.id),
            (DocumentGrant.subject_type == 'group') & DocumentGrant.subject_id.in_(group_ids)),
    )
    return Document.disabled.is_(False) & or_(Document.restricted.is_(False), grants.exists())


def authorize_version(db, principal, version_id, maintain=False):
    version = db.get(DocumentVersion, version_id)
    if not version or version.workspace_id != principal.workspace_id or version.dedupe_active is None:
        raise HTTPException(404)
    authorize_document(db, principal, version.document_id, maintain)
    return version


def kb_view(db, principal, kb):
    caps = ['knowledge.read']
    if access_level(db, principal, kb) == 'maintain' and 'knowledge.maintain' in capabilities(principal.role):
        caps += ['knowledge.maintain', 'knowledge.grants']
    return s.KBView(id=kb.id, name=kb.name, description=kb.description, capabilities=caps,
                    embedding_model_id=kb.embedding_model_id, rerank_model_id=kb.rerank_model_id)


def paginate(items, offset, limit):
    return {'items': items[offset:offset+limit], 'total': len(items), 'offset': offset, 'limit': limit}


@router.get('/knowledge-bases', response_model=s.Page[s.KBLibraryView], operation_id='listKnowledgeBases', openapi_extra=PRIVATE)
def list_kbs(principal: P, offset: Offset = 0, limit: Limit = 20):
    with session_scope() as db:
        # Correlate grants to this library before paginating.
        allowed = select(KnowledgeBase).where(KnowledgeBase.workspace_id == principal.workspace_id,
            KnowledgeBase.deleted_at.is_(None), knowledge_grants(principal).where(
                KBGrant.kb_id == KnowledgeBase.id).exists())
        total = db.scalar(select(func.count()).select_from(allowed.subquery()))
        rows = db.scalars(allowed.order_by(KnowledgeBase.id).offset(offset).limit(limit)).all()
        views = {kb.id: kb_view(db, principal, kb) for kb in rows}
        managed = [key for key, view in views.items() if 'knowledge.maintain' in view.capabilities]
        published = (IndexGeneration.status == 'ready') & DocumentVersion.dedupe_active.is_(True) & (
            DocumentVersion.status != 'review_required')
        target = aliased(DocumentVersion)
        stats = db.execute(select(Document.kb_id, func.count(Document.id).label('documents'),
            func.count(case((published, 1))).label('published'),
            func.count(case((published & Document.disabled.is_(False), 1))).label('searchable'),
            func.max(case((published, Document.published_at))).label('published_at'),
            func.count(case((target.status == 'review_required', 1))).label('review'),
            func.count(case(((FirstPublication.status == 'failed') | (target.status.in_(['failed', 'cancelled'])), 1))).label('failed'),
            func.count(case((FirstPublication.status == 'pending', 1))).label('pending'))
            .outerjoin(IndexGeneration, IndexGeneration.id == Document.active_generation_id)
            .outerjoin(DocumentVersion, DocumentVersion.id == IndexGeneration.version_id)
            .outerjoin(FirstPublication, FirstPublication.document_id == Document.id)
            .outerjoin(target, target.id == FirstPublication.target_version_id)
            .where(Document.kb_id.in_(list(views)), Document.workspace_id == principal.workspace_id,
                   Document.deleted_at.is_(None), or_(Document.kb_id.in_(managed), visible_document_filter(principal, 'read')))
            .group_by(Document.kb_id)).all()
        by_kb = {row.kb_id: row for row in stats}
        items = []
        for kb in rows:
            counts = by_kb.get(kb.id)
            status = 'unpublished'
            if counts:
                if counts.published:
                    status = 'published' if counts.published == counts.documents else 'partial'
                elif counts.review:
                    status = 'review'
                elif counts.failed:
                    status = 'failed'
                elif counts.pending:
                    status = 'publishing'
            published_at = counts.published_at if counts else None
            items.append(s.KBLibraryView(**views[kb.id].model_dump(), can_answer=bool(counts and counts.searchable),
                publication_status=status, published_at=published_at.replace(tzinfo=UTC) if published_at else None,
                created_at=kb.created_at.replace(tzinfo=UTC) if kb.created_at else None))
        return {'items': items, 'total': total, 'offset': offset, 'limit': limit}



@router.get('/knowledge-model-options', response_model=list[s.KBModelOption],
            operation_id='listKnowledgeModelOptions', openapi_extra=PRIVATE)
def knowledge_model_options(principal: P, kb_id: str | None = None):
    with session_scope() as db:
        available = ModelProfile.is_current
        if kb_id:
            kb = authorize_kb(db, principal, kb_id, True)
            available = or_(available, ModelProfile.id.in_([kb.embedding_model_id, kb.rerank_model_id]))
        else:
            require_feature(principal, 'knowledge.create')
        return db.scalars(select(ModelProfile).where(
            ModelProfile.workspace_id == principal.workspace_id,
            ModelProfile.purpose.in_(['embedding', 'rerank']), available,
        ).order_by(ModelProfile.purpose, ModelProfile.model, ModelProfile.created_at.desc())).all()


def apply_model_selection(db, kb, data):
    for purpose in ('embedding', 'rerank'):
        field = purpose + '_model_id'
        if field not in data.model_fields_set:
            continue
        value = getattr(data, field)
        if value == getattr(kb, field):
            continue
        if value:
            model = db.get(ModelProfile, value)
            if not model or model.workspace_id != kb.workspace_id or model.purpose != purpose or not model.is_current:
                raise HTTPException(422)
        setattr(kb, field, value)


@router.post('/knowledge-bases', response_model=s.KBView, status_code=201,
             operation_id='createKnowledgeBase', openapi_extra=PRIVATE)
def create_kb(data: s.KBCreate, principal: P):
    from rag_api.retrieval.profiles import ProfileInput

    require_feature(principal, 'knowledge.create')
    with session_scope() as db:
        kb = KnowledgeBase(workspace_id=principal.workspace_id, name=data.name, description=data.description)
        apply_model_selection(db, kb, data)
        db.add(kb)
        db.flush()
        db.add(KBGrant(workspace_id=principal.workspace_id, kb_id=kb.id,
                       subject_type='user', subject_id=principal.id, access='maintain'))
        if data.retrieval_defaults is not None:
            profile = ProfileInput(name='默认检索配置', **data.retrieval_defaults.model_dump(exclude_none=True))
            db.add(RetrievalProfile(kb_id=kb.id, revision=1, **profile.model_dump()))
        db.flush()
        return kb_view(db, principal, kb)


@router.get('/knowledge-bases/{kb_id}', response_model=s.KBView, operation_id='getKnowledgeBase', openapi_extra=PRIVATE)
def get_kb(kb_id: str, principal: P):
    with session_scope() as db:
        return kb_view(db, principal, authorize_kb(db, principal, kb_id))


@router.patch('/knowledge-bases/{kb_id}', response_model=s.KBView, operation_id='updateKnowledgeBase', openapi_extra=PRIVATE)
def update_kb(kb_id: str, data: s.KBUpdate, principal: P):
    from rag_api.retrieval.profiles import ProfileInput

    with session_scope() as db:
        db.get(KnowledgeBase, kb_id, with_for_update=True)
        kb = authorize_kb(db, principal, kb_id, True)
        if data.retrieval_defaults is not None:
            latest = db.scalar(select(RetrievalProfile).where(RetrievalProfile.kb_id == kb_id)
                               .order_by(RetrievalProfile.revision.desc()).limit(1))
            if 'expected_profile_id' in data.model_fields_set and data.expected_profile_id != (latest.id if latest else None):
                raise HTTPException(409)
            prior = ProfileInput.model_validate(latest, from_attributes=True) if latest else ProfileInput(name='默认检索配置')
            changes = data.retrieval_defaults.model_dump(exclude_none=True)
            for optional in ('score_threshold', 'semantic_weight'):
                if optional in data.retrieval_defaults.model_fields_set:
                    changes[optional] = getattr(data.retrieval_defaults, optional)
            updated = prior.model_copy(update=changes)
            if updated != prior:
                db.add(RetrievalProfile(kb_id=kb_id, revision=latest.revision + 1 if latest else 1,
                                        **updated.model_dump()))
        apply_model_selection(db, kb, data)
        kb.name, kb.description = data.name, data.description
        return kb_view(db, principal, kb)


@router.delete('/knowledge-bases/{kb_id}', status_code=204, operation_id='deleteKnowledgeBase', openapi_extra=PRIVATE)
def delete_kb(kb_id: str, principal: P):
    with session_scope() as db:
        db.get(KnowledgeBase, kb_id, with_for_update=True)
        kb = authorize_kb(db, principal, kb_id, True)
        kb.deleted_at = utcnow()
        doc_ids = select(Document.id).where(Document.kb_id == kb.id)
        db.execute(update(DocumentVersion).where(
            DocumentVersion.document_id.in_(doc_ids), DocumentVersion.dedupe_active.is_(True),
            DocumentVersion.retired_at.is_(None),
        ).values(retired_at=kb.deleted_at))


def grant_snapshot(db, resource):
    if isinstance(resource, Document):
        rows = db.scalars(select(DocumentGrant).where(DocumentGrant.document_id == resource.id))
        restricted = resource.restricted
    else:
        rows = db.scalars(select(KBGrant).where(KBGrant.kb_id == resource.id))
        restricted = None
    grants = [s.Grant(subject_type=g.subject_type, subject_id=g.subject_id,
                      access=g.access if restricted is None else 'read') for g in rows]
    token = revision([(g.subject_type, g.subject_id, g.access) for g in grants], restricted)
    if restricted is None:
        return s.GrantsInput(grants=grants, revision=token)
    return s.DocumentGrantsInput(grants=grants, restricted=restricted, revision=token)


@router.get('/knowledge-bases/{kb_id}/grants', response_model=s.GrantsInput, operation_id='getKnowledgeBaseGrants', openapi_extra=PRIVATE)
def get_grants(kb_id: str, principal: P):
    with session_scope() as db:
        return grant_snapshot(db, authorize_kb(db, principal, kb_id, True))


@router.put('/knowledge-bases/{kb_id}/grants', response_model=s.GrantsInput, operation_id='setKnowledgeBaseGrants', openapi_extra=PRIVATE)
def set_grants(kb_id: str, data: s.GrantsInput, principal: P):
    with session_scope() as db:
        authorize_kb(db, principal, kb_id, True)
        kb = db.get(KnowledgeBase, kb_id, with_for_update=True, populate_existing=True)
        authorize_kb(db, principal, kb_id, True)
        check_revision(data.revision, grant_snapshot(db, kb).revision)
        subjects = set()
        for grant in data.grants:
            subject = db.get(User if grant.subject_type == 'user' else Group, grant.subject_id)
            if not subject or subject.workspace_id != principal.workspace_id:
                raise HTTPException(422)
            key = (grant.subject_type, grant.subject_id)
            if key in subjects:
                raise HTTPException(422)
            subjects.add(key)
        db.execute(delete(KBGrant).where(KBGrant.kb_id == kb_id))
        db.add_all([KBGrant(workspace_id=principal.workspace_id, kb_id=kb_id, **g.model_dump()) for g in data.grants])
        db.flush()
        return grant_snapshot(db, kb)


@router.get('/knowledge-bases/{kb_id}/documents', response_model=s.Page[s.DocumentView], operation_id='listDocuments', openapi_extra=PRIVATE)
def documents(kb_id: str, principal: P, offset: Offset = 0, limit: Limit = 20):
    with session_scope() as db:
        kb = authorize_kb(db, principal, kb_id)
        access = access_level(db, principal, kb)
        allowed = visible_document_filter(principal, access)
        maintain = access == 'maintain' and 'knowledge.maintain' in capabilities(principal.role)
        latest_status = select(DocumentVersion.status).where(
            DocumentVersion.document_id == Document.id, DocumentVersion.dedupe_active.is_(True),
        ).order_by(DocumentVersion.created_at.desc(), DocumentVersion.id.desc()).limit(1).scalar_subquery()
        rows = db.execute(select(Document, IndexGeneration.version_id, latest_status, FirstPublication)
                          .outerjoin(IndexGeneration, IndexGeneration.id == Document.active_generation_id)
                          .outerjoin(FirstPublication, FirstPublication.document_id == Document.id)
                          .where(Document.kb_id == kb_id, Document.deleted_at.is_(None), allowed)
                          .order_by(Document.id))
        return paginate([s.DocumentView(
            id=d.id, filename=d.filename, active_version_id=v, disabled=d.disabled,
            ingestion_status=status if maintain else None,
            can_publish=maintain and not d.disabled and status == 'preview_ready' and (
                v is None or (publication is not None and publication.status == 'failed'
                              and publication.expected_generation_id == d.active_generation_id)
            ),
            first_publication_status=publication.status if maintain and publication else None,
            publication_error_code=publication.error_code if maintain and publication else None,
        ) for d, v, status, publication in rows], offset, limit)


@router.get('/documents/{document_id}/grants', response_model=s.DocumentGrantsInput,
            operation_id='getDocumentGrants', openapi_extra=PRIVATE)
def get_document_grants(document_id: str, principal: P):
    with session_scope() as db:
        doc = authorize_document(db, principal, document_id, True)
        db.get(Document, doc.id, with_for_update=True, populate_existing=True)
        authorize_document(db, principal, doc.id, True)
        return grant_snapshot(db, doc)


@router.put('/documents/{document_id}/grants', response_model=s.DocumentGrantsInput,
            operation_id='setDocumentGrants', openapi_extra=PRIVATE)
def set_document_grants(document_id: str, data: s.DocumentGrantsInput, principal: P):
    with session_scope() as db:
        doc = authorize_document(db, principal, document_id, True)
        db.get(Document, doc.id, with_for_update=True, populate_existing=True)
        authorize_document(db, principal, doc.id, True)
        check_revision(data.revision, grant_snapshot(db, doc).revision)
        subjects = {(grant.subject_type, grant.subject_id) for grant in data.grants}
        if len(subjects) != len(data.grants) or any(grant.access != 'read' for grant in data.grants):
            raise HTTPException(422)
        for kind, subject_id in subjects:
            subject = db.get(User if kind == 'user' else Group, subject_id)
            if not subject or subject.workspace_id != principal.workspace_id:
                raise HTTPException(422)
        doc.restricted = data.restricted
        db.execute(delete(DocumentGrant).where(DocumentGrant.document_id == doc.id))
        db.add_all([DocumentGrant(workspace_id=principal.workspace_id, document_id=doc.id,
                                  subject_type=kind, subject_id=subject_id)
                    for kind, subject_id in subjects])
        db.flush()
        return grant_snapshot(db, doc)


def upload_view(db, record):
    document = db.get(Document, record.document_id)
    if document.deleted_at is not None:
        raise HTTPException(409, detail='upload_document_deleted')
    if db.get(DocumentVersion, record.version_id).dedupe_active is None:
        raise HTTPException(409, detail='upload_version_expired')
    return s.UploadView(document_id=record.document_id, version_id=record.version_id,
                        job_id=record.job_id, status=db.get(IngestionJob, record.job_id).status)


def read_segment_rules(raw):
    if raw is None:
        return None
    try:
        return s.SegmentRules.model_validate_json(raw)
    except ValidationError as exc:
        raise HTTPException(422) from exc


@router.post('/segment-preview', response_model=s.SegmentPreview,
             operation_id='previewDocumentSegments', openapi_extra=PRIVATE)
def preview_segments(principal: P, file: Annotated[UploadFile, File()],
                     segment_rules: Annotated[str, Form(max_length=2048)],
                     kb_id: Annotated[str | None, Form()] = None):
    from rag_api.ingestion.parser import ParserFailure, parse_isolated

    if kb_id:
        with session_scope() as db:
            authorize_kb(db, principal, kb_id, True)
    else:
        require_feature(principal, 'knowledge.create')
    rules = read_segment_rules(segment_rules)
    filename = file.filename or ''
    profile = STRUCTURED_UPLOAD_PROFILES.get(PurePath(filename).suffix.lower())
    if not profile:
        raise HTTPException(415)
    settings = get_settings()
    data = file.file.read(settings.upload_max_bytes + 1)
    if len(data) > settings.upload_max_bytes:
        raise HTTPException(413)
    try:
        chunks = parse_isolated(data, filename, timeout=settings.parsing_timeout_seconds,
                                cpu_seconds=settings.parsing_timeout_seconds,
                                memory_bytes=settings.structured_parser_memory_bytes,
                                parser_command=settings.document_parser_command, parser_version=profile[0],
                                chunker_version=profile[1], segment_rules=rules.model_dump(exclude_none=True))
    except ParserFailure as exc:
        raise HTTPException(422, detail=exc.code) from exc
    return s.SegmentPreview(total=len(chunks), chunks=[chunk['text'] for chunk in chunks[:10]])


@router.post('/knowledge-bases/{kb_id}/documents', response_model=s.UploadView, status_code=202,
             operation_id='uploadDocument', openapi_extra=PRIVATE)
def upload(kb_id: str, principal: P, request: Request,
                 file: Annotated[UploadFile, File()],
                 idempotency_key: Annotated[str, Header(min_length=1, max_length=128)],
                 mode: Annotated[Literal['general', 'parent_child', 'qa'], Form()] = 'general',
                 segment_rules: Annotated[str | None, Form(max_length=2048)] = None,
                 source_version_id: Annotated[str | None, Form(min_length=36, max_length=36)] = None):
    with session_scope() as db:
        authorize_kb(db, principal, kb_id, True)
    filename = PurePath((file.filename or '').replace('\\', '/')).name
    if not filename or len(filename) > 255 or PurePath(filename).suffix.lower() not in UPLOAD_FORMATS:
        raise HTTPException(415)
    # Sync endpoint: file reads, hashing, SQLAlchemy and boto3 all run in FastAPI's
    # worker threadpool, keeping the ASGI event loop free during network I/O.
    data = file.file.read(get_settings().upload_max_bytes + 1)
    if not data:
        raise HTTPException(422)
    if len(data) > get_settings().upload_max_bytes:
        raise HTTPException(413)
    digest = hashlib.sha256(data).hexdigest()
    identity = digest + ':' + filename
    if mode != 'general':
        identity += ':' + mode
    rules = read_segment_rules(segment_rules)
    if rules:
        identity += ':' + rules.model_dump_json(exclude_none=True)
    if source_version_id:
        identity += ':edit:' + source_version_id
        if rules is None:
            raise HTTPException(422)
    fingerprint = hashlib.sha256(identity.encode()).hexdigest()
    def previous(db, *, lock=False):
        query = select(UploadRequest).where(UploadRequest.workspace_id == principal.workspace_id,
            UploadRequest.user_id == principal.id, UploadRequest.kb_id == kb_id, UploadRequest.key == idempotency_key)
        return db.scalar(query.with_for_update() if lock else query)
    with session_scope() as db:
        prior = previous(db)
        if prior:
            if prior.fingerprint != fingerprint:
                raise HTTPException(409)
            return upload_view(db, prior)
    from rag_api.ingestion.storage import get_s3_client
    # Upload outside the DB transaction. The random private object is never a publication.
    key = f'{principal.workspace_id}/originals/{uuid4()}'
    store = get_s3_client()
    store.put_object(Bucket=get_settings().object_store.bucket, Key=key, Body=data,
                     ContentType='application/octet-stream')
    used_object = False
    try:
        with session_scope() as db:
            authorize_kb(db, principal, kb_id, True)
            # Serialize duplicate submissions and stale document edits before reading the request key.
            db.scalar(select(KnowledgeBase).where(KnowledgeBase.id == kb_id).with_for_update())
            prior = previous(db, lock=True)
            if prior:
                if prior.fingerprint != fingerprint:
                    raise HTTPException(409)
                return upload_view(db, prior)
            authorize_kb(db, principal, kb_id, True)
            doc = db.scalar(select(Document).where(Document.kb_id == kb_id,
                Document.filename == filename, Document.deleted_at.is_(None))
                .order_by(Document.id).limit(1).with_for_update())
            if source_version_id:
                if not doc:
                    raise HTTPException(404)
                source = authorize_version(db, principal, source_version_id, maintain=True)
                latest = latest_edit_version(db, doc.id, lock=True)
                if (doc.disabled or not latest or latest.id != source.id
                        or source.document_id != doc.id or source.content_hash != digest):
                    raise HTTPException(409, detail='document_edit_conflict')
            if doc is None:
                doc = Document(workspace_id=principal.workspace_id, kb_id=kb_id, filename=filename)
                db.add(doc)
                db.flush()
            parser_version, chunker_version = STRUCTURED_UPLOAD_PROFILES.get(
                PurePath(filename).suffix.lower(), STRUCTURED_PROFILE)
            generation_model_id = None
            if mode == 'qa':
                model = default_model(db, principal.workspace_id, 'generation')
                if model is None:
                    raise HTTPException(409)
                generation_model_id = model.id
                chunker_version += f':qa:{model.id}'
            elif mode == 'parent_child':
                chunker_version += ':parent_child'
            if rules:
                # Keep the parser profile prefix for the worker and fit the frozen DB identity.
                suffix = hashlib.sha256((chunker_version + rules.model_dump_json(exclude_none=True) + (source_version_id or '')).encode()).hexdigest()[:32]
                chunker_version = chunker_version.split(':', 1)[0] + ':' + suffix
            version = db.scalar(select(DocumentVersion).where(DocumentVersion.document_id == doc.id,
                DocumentVersion.content_hash == digest, DocumentVersion.parser_version == parser_version,
                DocumentVersion.chunker_version == chunker_version, DocumentVersion.dedupe_active.is_(True)))
            if version is None:
                version = DocumentVersion(workspace_id=principal.workspace_id, document_id=doc.id,
                    content_hash=digest, original_key=key, parser_version=parser_version,
                    chunker_version=chunker_version, mode=mode,
                    generation_model_id=generation_model_id, segment_rules=rules.model_dump(exclude_none=True) if rules else None)
                db.add(version)
                db.flush()
                job = IngestionJob(workspace_id=principal.workspace_id, version_id=version.id,
                                   trace_id=request.state.trace_id)
                db.add(job)
                db.flush()
                db.add(OutboxEvent(workspace_id=principal.workspace_id, job_id=job.id))
                from rag_api.retrieval.publication import queue_upload_publication
                queue_upload_publication(db, principal, doc, version)
                used_object = True
            else:
                job = db.scalar(select(IngestionJob).where(IngestionJob.version_id == version.id))
            record = UploadRequest(workspace_id=principal.workspace_id, user_id=principal.id,
                kb_id=kb_id, key=idempotency_key, fingerprint=fingerprint,
                document_id=doc.id, version_id=version.id, job_id=job.id)
            db.add(record)
            db.flush()
            result = upload_view(db, record)
        return result
    except IntegrityError as exc:
        used_object = False
        with session_scope() as db:
            prior = previous(db)
            if prior and prior.fingerprint == fingerprint:
                return upload_view(db, prior)
        raise HTTPException(409) from exc
    except Exception:
        used_object = False
        raise
    finally:
        if not used_object:
            store.delete_object(Bucket=get_settings().object_store.bucket, Key=key)


def latest_edit_version(db, document_id, *, lock=False):
    query = select(DocumentVersion).where(
        DocumentVersion.document_id == document_id, DocumentVersion.dedupe_active.is_(True),
    ).order_by(DocumentVersion.created_at.desc(), DocumentVersion.id.desc()).limit(1)
    return db.scalar(query.with_for_update() if lock else query)


@router.get('/documents/{document_id}/segment-settings', response_model=s.DocumentSegmentSettings,
            operation_id='getDocumentSegmentSettings', openapi_extra=PRIVATE)
def document_segment_settings(document_id: str, principal: P):
    with session_scope() as db:
        doc = authorize_document(db, principal, document_id, maintain=True)
        version = latest_edit_version(db, doc.id)
        if not version or doc.disabled:
            raise HTTPException(409)
        return s.DocumentSegmentSettings(version_id=version.id, mode=version.mode,
                                         rules=version.segment_rules)


@router.get('/documents/{document_id}/versions', response_model=s.Page[s.VersionView], operation_id='listDocumentVersions', openapi_extra=PRIVATE)
def versions(document_id: str, principal: P, offset: Offset = 0, limit: Limit = 20):
    with session_scope() as db:
        authorize_document(db, principal, document_id)
        rows = db.execute(select(DocumentVersion, IngestionJob.id).join(IngestionJob,
            IngestionJob.version_id == DocumentVersion.id).where(
                DocumentVersion.document_id == document_id, DocumentVersion.dedupe_active.is_(True))
            .order_by(DocumentVersion.created_at, DocumentVersion.id))
        return paginate([s.VersionView(id=v.id, document_id=document_id, status=v.status,
            created_at=v.created_at.replace(tzinfo=UTC), job_id=job_id, mode=v.mode)
            for v, job_id in rows], offset, limit)


@router.get('/versions/{version_id}/chunks', response_model=s.Page[s.ChunkView], operation_id='listVersionChunks', openapi_extra=PRIVATE)
def chunks(version_id: str, principal: P, offset: Offset = 0, limit: Limit = 20):
    with session_scope() as db:
        version = authorize_version(db, principal, version_id)
        if version.status == 'review_required':
            authorize_version(db, principal, version_id, maintain=True)
        rows = db.scalars(select(Chunk).where(Chunk.version_id == version_id).order_by(Chunk.ordinal, Chunk.id))
        return paginate([s.ChunkView.model_validate(c) for c in rows], offset, limit)


def _presentation_review_source(db, principal, version_id):
    version = authorize_version(db, principal, version_id, maintain=True)
    if version.status != 'review_required':
        raise HTTPException(404)
    chunk = db.scalar(select(Chunk).where(Chunk.version_id == version_id).order_by(Chunk.ordinal).limit(1))
    artifact_hash = chunk.location.get('artifact_sha256') if chunk else None
    if not artifact_hash:
        raise HTTPException(404)
    return version.original_key, artifact_hash, version.content_hash


@router.get('/versions/{version_id}/review-items', response_model=list[s.PresentationReviewItem],
            operation_id='listPresentationReviewItems', openapi_extra=PRIVATE)
def presentation_review_items(version_id: str, principal: P, response: Response):
    with session_scope() as db:
        source = _presentation_review_source(db, principal, version_id)
    result = read_review_items(*source)
    response.headers['Cache-Control'] = 'private, no-store'
    return result


@router.get('/versions/{version_id}/review-items/{element_id}/image',
            operation_id='getPresentationReviewImage', openapi_extra=PRIVATE, response_class=Response,
            responses={200: {'content': {'image/png': {}, 'image/jpeg': {}, 'image/gif': {}}}})
def presentation_review_image(version_id: str, element_id: str, principal: P):
    with session_scope() as db:
        source = _presentation_review_source(db, principal, version_id)
    item = next((row for row in read_review_items(*source) if row['element_id'] == element_id), None)
    if item is None or not item['has_image']:
        raise HTTPException(404)
    image, mime = read_review_image(source[0], source[2], item['shape'])
    return Response(image, media_type=mime, headers={'Cache-Control': 'private, no-store',
                                                     'X-Content-Type-Options': 'nosniff'})


@router.get('/knowledge-bases/{kb_id}/versions/{version_id}/chunks/{chunk_id}',
            response_model=s.ChunkSourceView, operation_id='getChunkSource', openapi_extra=PRIVATE)
def chunk_source(kb_id: str, version_id: str, chunk_id: str, principal: P, response: Response):
    with session_scope() as db:
        version = authorize_version(db, principal, version_id)
        if version.status == 'review_required':
            authorize_version(db, principal, version_id, maintain=True)
        document = db.get(Document, version.document_id)
        chunk = db.get(Chunk, chunk_id)
        if (document.kb_id != kb_id or chunk is None or chunk.version_id != version.id
                or chunk.workspace_id != principal.workspace_id):
            raise HTTPException(404)
        response.headers['Cache-Control'] = 'private, no-store'
        return s.ChunkSourceView(filename=document.filename, chunk=s.ChunkView.model_validate(chunk))


@router.get('/versions/{version_id}/source', operation_id='downloadVersionSource', openapi_extra=PRIVATE,
            responses={200: {'content': {'application/octet-stream': {'schema': {'type': 'string', 'format': 'binary'}}}}})
def source(version_id: str, principal: P, inline_pdf: bool = False):
    with session_scope() as db:
        version = authorize_version(db, principal, version_id)
        key = version.original_key
        if inline_pdf:
            doc = authorize_document(db, principal, version.document_id, maintain=True)
            if not doc.filename.lower().endswith('.pdf'):
                raise HTTPException(415)
    from rag_api.ingestion.storage import get_s3_client
    try:
        body = get_s3_client().get_object(Bucket=get_settings().object_store.bucket, Key=key)['Body']
    except ClientError as exc:
        if exc.response['Error']['Code'] in {'NoSuchKey', '404'}:
            raise HTTPException(404) from exc
        raise
    def stream():
        try:
            yield from body.iter_chunks(chunk_size=65536)
        finally:
            body.close()
    return StreamingResponse(stream(), media_type='application/pdf' if inline_pdf else 'application/octet-stream',
                             headers={'Content-Disposition': 'inline' if inline_pdf else 'attachment', 'X-Content-Type-Options': 'nosniff',
                                      'Cache-Control': 'private, no-store'})


@router.delete('/documents/{document_id}', status_code=204, operation_id='deleteDocument', openapi_extra=PRIVATE)
def delete_document(document_id: str, principal: P):
    with session_scope() as db:
        db.get(Document, document_id, with_for_update=True)
        doc = authorize_document(db, principal, document_id, True)
        doc.deleted_at = utcnow()
        db.execute(update(DocumentVersion).where(
            DocumentVersion.document_id == doc.id, DocumentVersion.dedupe_active.is_(True),
            DocumentVersion.retired_at.is_(None),
        ).values(retired_at=doc.deleted_at))


@router.put('/documents/{document_id}/availability', response_model=s.DocumentAvailability,
            operation_id='setDocumentAvailability', openapi_extra=PRIVATE)
def set_document_availability(document_id: str, payload: s.DocumentAvailability, principal: P):
    with session_scope() as db:
        db.get(Document, document_id, with_for_update=True)
        authorize_document(db, principal, document_id, True).disabled = payload.disabled
    return payload


@router.get('/jobs/{job_id}', response_model=s.JobView, operation_id='getJob', openapi_extra=PRIVATE)
def get_job(job_id: str, principal: P):
    from rag_api.ingestion.service import job_view

    with session_scope() as db:
        job = db.get(IngestionJob, job_id)
        if not job:
            raise HTTPException(404)
        authorize_version(db, principal, job.version_id)
        version = db.get(DocumentVersion, job.version_id)
        document = db.get(Document, version.document_id)
        kb = db.get(KnowledgeBase, document.kb_id)
        can_manage = ('knowledge.maintain' in capabilities(principal.role)
                      and access_level(db, principal, kb) == 'maintain')
        result = job_view(job, can_manage=can_manage)
        if can_manage and not document.disabled and version.status == job.status == 'review_required':
            latest = latest_edit_version(db, document.id)
            if latest and latest.id == version.id:
                if document.filename.lower().endswith('.pdf'):
                    has_chunks = db.scalar(select(Chunk.id).where(Chunk.version_id == version.id).limit(1)) is not None
                    result['can_review_pdf'] = has_chunks
                result['can_review_pptx'] = document.filename.lower().endswith('.pptx')
        return s.JobView(**result)


@router.post('/versions/{version_id}/pdf-review', response_model=s.JobView, status_code=202,
             operation_id='submitPDFReview', openapi_extra=PRIVATE)
def submit_pdf_review(version_id: str, data: s.PDFReviewDecision, principal: P):
    return submit_document_review(version_id, data, principal)


@router.post('/versions/{version_id}/pptx-review', response_model=s.JobView, status_code=202,
             operation_id='submitPresentationReview', openapi_extra=PRIVATE)
def submit_pptx_review(version_id: str, data: s.PPTXReviewDecision, principal: P):
    return submit_document_review(version_id, data, principal)


def submit_document_review(version_id, data, principal):
    from rag_api.ingestion.service import job_view
    from rag_api.retrieval.publication import (
        lock_document_for_publication,
        queue_upload_publication,
    )

    with session_scope() as db:
        version = authorize_version(db, principal, version_id, maintain=True)
        doc = lock_document_for_publication(db, principal, version.document_id)
        latest = latest_edit_version(db, doc.id, lock=True)
        if doc.disabled or not latest or latest.id != version.id:
            raise HTTPException(409)
        job = db.scalar(select(IngestionJob).where(IngestionJob.version_id == version_id).with_for_update())
        if not job:
            raise HTTPException(404)
        presentation = isinstance(data, s.PPTXReviewDecision)
        if not doc.filename.lower().endswith('.pptx' if presentation else '.pdf'):
            raise HTTPException(409)
        if presentation:
            data.checked_elements = sorted(set(data.checked_elements))
        if job.review_decision:
            if any(job.review_decision.get(k) != v for k, v in data.model_dump().items()):
                raise HTTPException(409)
            return job_view(job)
        if version.status != 'review_required' or job.status != 'review_required':
            raise HTTPException(409)
        missing = set()
        if not presentation:
            missing = {int(p) for p in (job.review_locations or {}).get('pdf_page_unreadable', [])}
            blank, omitted = set(data.blank_pages), set(data.omitted_pages)
            if blank & omitted or (blank | omitted) != missing:
                raise HTTPException(422)
        publication = db.get(FirstPublication, doc.id, with_for_update=True)
        if publication and (publication.target_version_id != version.id
                            or publication.expected_generation_id != doc.active_generation_id):
            raise HTTPException(409)
        chunks = db.scalars(select(Chunk).where(Chunk.version_id == version.id)).all()
        if not chunks or any(not row.text.strip() or not row.location.get('artifact_sha256')
                             or not row.location.get('rag_source_v1', {}).get('spans') for row in chunks):
            raise HTTPException(409)
        artifact_hash = chunks[0].location['artifact_sha256']
        if any(row.location['artifact_sha256'] != artifact_hash for row in chunks):
            raise HTTPException(409)
        if presentation:
            items = read_review_items(version.original_key, artifact_hash, version.content_hash, require_complete=True)
            if set(data.checked_elements) != {item['element_id'] for item in items}:
                raise HTTPException(422)
        # A page omitted from the approved text must really be absent from the stored preview.
        for row in chunks:
            for span in row.location['rag_source_v1']['spans']:
                bounds = span.get('page_span')
                if span.get('page') in missing or (
                        bounds and any(bounds[0] <= page <= bounds[1] for page in missing)):
                    raise HTTPException(409)
        job.review_decision = data.model_dump() | {'reviewer': principal.id, 'at': utcnow().isoformat(),
                                                   'artifact_sha256': artifact_hash}
        job.status = version.status = 'queued'
        job.error_code, job.next_attempt_at, job.attempts = None, None, 0
        db.add(OutboxEvent(workspace_id=job.workspace_id, job_id=job.id))
        queue_upload_publication(db, principal, doc, version)
        return job_view(job)


def change_job(job_id, principal, action):
    with session_scope() as db:
        job = db.get(IngestionJob, job_id)
        if not job:
            raise HTTPException(404)
        authorize_version(db, principal, job.version_id, True)
    from rag_api.ingestion.service import cancel_job, retry_job
    try:
        return (retry_job if action == 'retry' else cancel_job)(job_id)
    except ValueError as exc:
        raise HTTPException(409) from exc


@router.post('/jobs/{job_id}/retry', response_model=s.JobView, operation_id='retryJob', openapi_extra=PRIVATE)
def retry_job(job_id: str, principal: P):
    return change_job(job_id, principal, 'retry')


@router.post('/jobs/{job_id}/cancel', response_model=s.JobView, operation_id='cancelJob', openapi_extra=PRIVATE)
def cancel_job(job_id: str, principal: P):
    return change_job(job_id, principal, 'cancel')
