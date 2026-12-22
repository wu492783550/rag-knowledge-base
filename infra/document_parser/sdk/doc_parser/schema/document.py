from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from doc_parser.schema.version import SCHEMA_VERSION

BBox = Annotated[list[float], Field(min_length=4, max_length=4)]
TextStyle = Literal["bold", "italic", "underline", "strike", "sup", "sub"]
LinkKind = Literal["external", "internal", "mailto", "file", "unknown"]
FileType = Literal["pdf", "docx", "pptx", "xlsx", "unknown"]
JobStatus = Literal["pending", "running", "passed", "degraded", "failed"]
IssueSeverity = Literal["info", "warning", "error"]
LayoutComplexity = Literal["simple", "medium", "complex"]
ScanQuality = Literal["high", "medium", "low"]
MinerUTier = Literal["auto", "flash", "basic", "standard", "advanced"]


class Link(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = ""
    kind: LinkKind = "unknown"
    start: int | None = None
    end: int | None = None
    tooltip: str | None = None


class TextSpan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str
    start: int
    end: int
    styles: list[TextStyle] = Field(default_factory=list)
    link: Link | None = None
    kind: Literal["text", "formula", "code"] = "text"

    @model_validator(mode="after")
    def _styles_ok(self) -> TextSpan:
        if "sup" in self.styles and "sub" in self.styles:
            raise ValueError("sup and sub styles are mutually exclusive")
        return self


class HeaderFooter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str
    pages: Literal["all"] | list[int] = "all"
    bbox_hint: Literal["top", "bottom"] | None = None
    links: list[Link] = Field(default_factory=list)


class CellRangeRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sheet_name: str = Field(min_length=1)
    cell_range: str = Field(min_length=1)


class SourceRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    adapter: str
    block_id: str | None = None
    mineru_index: int | None = None
    parse_mode: str | None = None
    sheet_name: str | None = None
    cell_ranges: list[CellRangeRef] = Field(default_factory=list)


class SourceInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str
    file_type: FileType
    size: int
    sha256: str


class PageGeometry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    page: int
    width_pt: float
    height_pt: float
    rotation: int = 0

    @field_validator("page")
    @classmethod
    def _page_positive(cls, v: int) -> int:
        if v < 1:
            raise ValueError("page is 1-based")
        return v


class DocMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = None
    author: str | None = None
    page_count: int | None = None
    language: str | None = None
    created_at: str | None = None
    headers: list[HeaderFooter] = Field(default_factory=list)
    footers: list[HeaderFooter] = Field(default_factory=list)


class IndexingPolicy(BaseModel):
    model_config = ConfigDict(extra='forbid')
    allow_inferred_headers: bool = False
    allow_unstructured_ocr: bool = False
    allow_unverified_vlm: bool = False
    allow_unverified_model_text: bool = False


class ParseInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    adapter: str
    parser_version: str
    enhancers: list[str] = Field(default_factory=list)
    fallback_chain: list[str] = Field(default_factory=list)
    quality_score: float | None = None
    quality_status: Literal['unassessed', 'passed', 'review_required'] = 'unassessed'
    quality_issues: list[str] = Field(default_factory=list)
    quality_thresholds: dict[str, float] | None = None
    pdf_blank_pages: list[int] = Field(default_factory=list)
    pdf_model_text_review_pages: list[int] = Field(default_factory=list)
    indexing_policy: IndexingPolicy = Field(default_factory=IndexingPolicy)
    warnings: list[str] = Field(default_factory=list)
    duration_ms: int | None = None
    mineru_tier: str | None = None


class ParseError(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    message: str
    element_id: str | None = None
    severity: IssueSeverity = "error"


class Relationship(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    from_id: str = Field(alias="from")
    to: str
    type: str


class TableCell(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = ""
    row: int = 0
    col: int = 0
    rowspan: int = 1
    colspan: int = 1
    page: int | None = None
    bbox: BBox | None = None
    is_header: bool | None = None
    reread: str | None = None
    links: list[Link] = Field(default_factory=list)
    image_texts: dict[str, str] = Field(default_factory=dict)

    def content_text(self) -> str:
        return '\n'.join(text for text in [self.text, *self.image_texts.values()] if text)

    @classmethod
    def from_value(cls, value: Any, row: int = 0, col: int = 0) -> TableCell:
        if isinstance(value, TableCell):
            return value
        if isinstance(value, dict):
            return cls.model_validate(value)
        return cls(text="" if value is None else str(value), row=row, col=col)


class TableFragment(BaseModel):
    model_config = ConfigDict(extra='forbid')
    fragment_id: str
    page: int | None = None
    page_span: tuple[int, int] | None = None
    bbox: BBox | None = None
    source_ref: SourceRef | None = None
    row_start: int = Field(ge=0)
    row_end: int = Field(ge=0)
    repeated_headers: list[TableCell] = Field(default_factory=list)


class TablePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    caption: str | None = None
    headers: list[TableCell] = Field(default_factory=list)
    rows: list[list[TableCell]] = Field(default_factory=list)
    markdown: str | None = None
    merged_cells: list[dict[str, Any]] = Field(default_factory=list)
    inferred_header: bool = False
    header_confirmed: bool = False
    header_row_count: int = Field(default=1, ge=0)
    fragments: list[TableFragment] = Field(default_factory=list)

    @field_validator("headers", mode="before")
    @classmethod
    def _coerce_headers(cls, v: Any) -> Any:
        if v is None:
            return []
        return [TableCell.from_value(item, row=0, col=i) for i, item in enumerate(v)]

    @field_validator("rows", mode="before")
    @classmethod
    def _coerce_rows(cls, v: Any) -> Any:
        if v is None:
            return []
        out: list[list[TableCell]] = []
        for r, row in enumerate(v):
            out.append([TableCell.from_value(item, row=r, col=c) for c, item in enumerate(row)])
        return out


class ListItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    marker: str | None = None
    text: str
    spans: list[TextSpan] = Field(default_factory=list)
    children: list[ListItem] = Field(default_factory=list)


class ListPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ordered: bool = False
    start: int = 1
    items: list[ListItem] = Field(default_factory=list)


class TableCellLocation(BaseModel):
    model_config = ConfigDict(extra='forbid')
    table_id: str
    row: int = Field(ge=0)
    col: int = Field(ge=0)
    association: Literal['native', 'reviewed'] = 'native'


class ImagePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ref: str | None = None
    width: int | None = None
    height: int | None = None
    caption: str | None = None
    surrounding_text: str | None = None
    ocr_text: str | None = None
    text_in_elements: bool = False
    vlm_description: str | None = None
    vlm_verified: bool = False
    table_cell: TableCellLocation | None = None
    references: list[str] = Field(default_factory=list)
    is_decorative: bool = False
    links: list[Link] = Field(default_factory=list)


class FormulaPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    latex: str
    mathml: str | None = None


class CodePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str
    language: str | None = None


class ChartData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    headers: list[str] = Field(default_factory=list)
    rows: list[list[str]] = Field(default_factory=list)


class ChartPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["native", "image"]
    data: ChartData | None = None
    image_ref: str | None = None


class ElementBase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    page: int | None = None
    page_span: tuple[int, int] | None = None
    bbox: BBox | None = None
    parent_id: str | None = None
    path: list[str] = Field(default_factory=list)
    spans: list[TextSpan] = Field(default_factory=list)
    source_ref: SourceRef | None = None

    @field_validator("bbox")
    @classmethod
    def _bbox_ok(cls, v: BBox | None) -> BBox | None:
        if v is None:
            return v
        x0, y0, x1, y1 = v
        if x0 > x1 or y0 > y1:
            raise ValueError("bbox must satisfy x0<=x1 and y0<=y1")
        return v


class HeadingElement(ElementBase):
    type: Literal["heading"] = "heading"
    text: str
    level: int = Field(ge=1, le=6)


class ParagraphElement(ElementBase):
    type: Literal["paragraph"] = "paragraph"
    text: str


class ListElement(ElementBase):
    type: Literal["list"] = "list"
    list: ListPayload


class TableElement(ElementBase):
    type: Literal["table"] = "table"
    table: TablePayload


class ImageElement(ElementBase):
    type: Literal["image"] = "image"
    image: ImagePayload


class ChartElement(ElementBase):
    type: Literal["chart"] = "chart"
    chart: ChartPayload


class FormulaElement(ElementBase):
    type: Literal["formula"] = "formula"
    formula: FormulaPayload


class CodeElement(ElementBase):
    type: Literal["code"] = "code"
    code: CodePayload


class FootnoteElement(ElementBase):
    type: Literal["footnote"] = "footnote"
    text: str
    marker: str


class AsideElement(ElementBase):
    type: Literal["aside"] = "aside"
    text: str
    subtype: str | None = None


class LinkElement(ElementBase):
    type: Literal['link'] = 'link'
    text: str = ''
    link: Link


class PageBreakElement(ElementBase):
    type: Literal["page_break"] = "page_break"


Element = Annotated[
    HeadingElement
    | ParagraphElement
    | ListElement
    | TableElement
    | ImageElement
    | ChartElement
    | FormulaElement
    | CodeElement
    | FootnoteElement
    | AsideElement
    | LinkElement
    | PageBreakElement,
    Field(discriminator="type"),
]


class Document(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = SCHEMA_VERSION
    doc_id: str
    source: SourceInfo
    metadata: DocMetadata = Field(default_factory=DocMetadata)
    parse_info: ParseInfo
    page_geometry: list[PageGeometry] = Field(default_factory=list)
    elements: list[Element] = Field(default_factory=list)
    relationships: list[Relationship] = Field(default_factory=list)
    errors: list[ParseError] = Field(default_factory=list)
