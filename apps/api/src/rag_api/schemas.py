from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Page[T](BaseModel):
    items: list[T]
    total: int
    offset: int
    limit: int


class UserView(BaseModel):
    id: str
    username: str
    role: str
    capabilities: list[str]


class LoginInput(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=1024)


class SessionView(BaseModel):
    user: UserView
    csrf_token: str


class UserInput(LoginInput):
    role: Literal['admin', 'maintainer', 'member', 'evaluator'] = 'member'
    password: str = Field(min_length=12, max_length=1024)


class KBModelOption(BaseModel):
    id: str
    purpose: Literal['embedding', 'rerank']
    model: str
    revision: str
    is_default: bool


class SegmentRules(BaseModel):
    model_config = ConfigDict(extra='forbid')
    separator: str = Field(default='\n\n', max_length=32)
    length: int = Field(default=1024, ge=64, le=4096)
    overlap: int = Field(default=50, ge=0, le=512)
    clean_whitespace: bool = False
    remove_links: bool = False
    qa_language: Literal['zh-CN', 'en'] | None = None

    @model_validator(mode='after')
    def check_overlap(self):
        if self.overlap > self.length // 2:
            raise ValueError('overlap_exceeds_half_length')
        return self


class DocumentSegmentSettings(BaseModel):
    version_id: str
    mode: Literal['general', 'parent_child', 'qa']
    rules: SegmentRules | None


class SegmentPreview(BaseModel):
    chunks: list[str]
    total: int


class KBInput(BaseModel):
    embedding_model_id: str | None = Field(default=None, min_length=36, max_length=36)
    rerank_model_id: str | None = Field(default=None, min_length=36, max_length=36)
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default='', max_length=10000)


class RetrievalControls(BaseModel):
    model_config = ConfigDict(extra='forbid')

    limit: int | None = Field(default=None, ge=1, le=20)
    max_rounds: int | None = Field(default=None, ge=1, le=2)


class KBRetrievalDefaults(RetrievalControls):
    semantic_weight: float | None = Field(default=None, ge=0, le=1)
    score_threshold: float | None = Field(default=None, ge=0, le=1)
    mode: Literal['keyword', 'dense', 'hybrid'] | None = None
    rerank: bool | None = None


class KBCreate(KBInput):
    retrieval_defaults: KBRetrievalDefaults | None = None


class KBUpdate(KBCreate):
    expected_profile_id: str | None = None


class KBView(KBInput):
    id: str
    capabilities: list[str]


class KBLibraryView(KBView):
    can_answer: bool
    publication_status: Literal['unpublished', 'publishing', 'partial', 'published', 'review', 'failed']
    published_at: datetime | None
    created_at: datetime | None


class GroupInput(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class GroupView(GroupInput):
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    id: str
    member_ids: list[str]


class MembersInput(BaseModel):
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    member_ids: list[str] = Field(max_length=1000)


class Grant(BaseModel):
    subject_type: Literal['user', 'group']
    subject_id: str
    access: Literal['read', 'maintain']


class GrantsInput(BaseModel):
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    grants: list[Grant] = Field(max_length=1000)


class DocumentGrantsInput(GrantsInput):
    restricted: bool


class DocumentView(BaseModel):
    id: str
    filename: str
    active_version_id: str | None = None
    disabled: bool = False
    ingestion_status: str | None = None
    can_publish: bool = False
    first_publication_status: Literal['pending', 'failed', 'published'] | None = None
    publication_error_code: str | None = None


class DocumentAvailability(BaseModel):
    disabled: bool


class VersionView(BaseModel):
    id: str
    document_id: str
    status: str
    created_at: datetime
    job_id: str
    mode: str = 'general'


class ChunkView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    ordinal: int
    text: str
    location: dict
    heading_path: list[str]


class ChunkSourceView(BaseModel):
    filename: str
    chunk: ChunkView


class PresentationReviewItem(BaseModel):
    element_id: str
    slide: int
    reasons: list[Literal['image_ocr_layout_review', 'image_chart_review', 'table_header_inferred']]
    excerpt: str
    has_image: bool


class UploadView(BaseModel):
    document_id: str
    version_id: str
    job_id: str
    status: str


class PDFReviewDecision(BaseModel):
    checked_text: Literal[True]
    blank_pages: list[int] = Field(default_factory=list)
    omitted_pages: list[int] = Field(default_factory=list)


class PPTXReviewDecision(BaseModel):
    checked_elements: list[str] = Field(min_length=1)


class JobView(BaseModel):
    id: str
    version_id: str
    status: str
    attempts: int
    error_code: str | None
    can_retry: bool
    can_cancel: bool
    can_review_pdf: bool = False
    can_review_pptx: bool = False
    reviewed_elements: list[str] = Field(default_factory=list)
    review_decision: PDFReviewDecision | None = None
    can_preview_review: bool = False
    review_locations: dict[str, list[str]] = Field(default_factory=dict)
