from __future__ import annotations

from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

from doc_parser.schema.document import (
    DocMetadata,
    Element,
    FileType,
    HeaderFooter,
    MinerUTier,
    PageGeometry,
)


class ParseOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    latency_sensitive: bool = False
    continuous_tables: bool = False
    normalize_pptx_ocr: bool = False
    preserve_docx_single_row: bool = False
    preserve_docx_unmarked_rows: bool = False
    verify_office_content: bool = False
    prefer_light_pdf: bool = False
    memory_recovery_ocr: bool = False
    verify_table_cells: bool = False
    scan_tables: bool = False
    rotate_empty_scan: bool = False
    scan_pdf: bool = False
    mineru_tier: MinerUTier = "auto"
    max_pages: int = 1000
    max_size_mb: int = 200
    include_hidden_sheets: bool = False
    pdf_window_size: int = 32
    pdf_window_overlap: int = 1
    page_count_hint: int | None = None
    enable_image_ocr: bool = True
    ocr_backend: Literal['auto', 'windows', 'paddle'] = 'auto'
    ocr_language: str = 'zh-Hans-CN'
    ocr_timeout_s: float = Field(default=30, gt=0)
    ocr_dpi: int = Field(default=180, ge=72, le=400)
    ocr_min_confidence: float = Field(default=.75, ge=0, le=1)
    enable_image_vlm: bool = False
    enable_chart_extract: bool = True
    enable_formula: bool = True
    vlm_endpoint: str | None = None
    vlm_max_calls: int = Field(default=50, ge=0, le=200)
    vlm_timeout_s: float = Field(default=30, gt=0)
    vlm_max_image_mb: int = Field(default=10, gt=0)


class PrecheckResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    file_type: FileType = "unknown"
    encrypted: bool = False
    has_text_layer: bool | None = None
    supports_light_pdf: bool = False
    scan_quality: str | None = None
    too_large: bool = False
    page_count: int | None = None
    size_bytes: int = 0
    sha256: str = ""
    language: str | None = None
    doc_kind: str | None = None
    layout_complexity: str | None = None
    suggested_tier: MinerUTier | None = None
    warnings: list[str] = Field(default_factory=list)


class RawDocument(BaseModel):
    """Adapter intermediate: same element schema, not yet normalized/validated."""

    model_config = ConfigDict(extra="forbid")

    adapter: str
    parser_version: str
    elements: list[Element] = Field(default_factory=list)
    page_geometry: list[PageGeometry] = Field(default_factory=list)
    headers: list[HeaderFooter] = Field(default_factory=list)
    footers: list[HeaderFooter] = Field(default_factory=list)
    metadata: DocMetadata = Field(default_factory=DocMetadata)
    extra: dict[str, Any] = Field(default_factory=dict)


@runtime_checkable
class DocumentAdapter(Protocol):
    format: str
    name: str

    def can_handle(self, path: str, precheck: PrecheckResult) -> bool: ...

    def parse(self, path: str, options: ParseOptions) -> RawDocument: ...

    def quality_hint(self) -> dict[str, Any]: ...
