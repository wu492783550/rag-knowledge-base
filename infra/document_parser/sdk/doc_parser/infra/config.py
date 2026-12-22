from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field

from doc_parser.schema.document import MinerUTier, IndexingPolicy


class PyMuPdfInfraConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: str = "infra"
    precheck: bool = True
    extract_annots: bool = True
    header_footer_candidates: bool = True


class PdfAdapterConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    primary: str = "mineru"
    mineru_config_path: str | None = None
    initial_tier: MinerUTier = "auto"
    tier_chain: list[str] = Field(default_factory=lambda: ["flash", "basic", "standard", "advanced"])
    # Accept legacy settings so existing configurations still load.
    fallback_engines: list[str] = Field(default_factory=list)
    allow_emergency_fallback: bool = False
    pymupdf: PyMuPdfInfraConfig = Field(default_factory=PyMuPdfInfraConfig)


class OfficeAdapterConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    primary: str
    fallback: list[str] = Field(default_factory=list)


class ValidatorConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    pass_threshold: float = Field(default=0.72, ge=0, le=1)
    text_extract_rate: float = 0.3
    garbled_rate: float = 0.05
    empty_element_rate: float = 0.2
    table_integrity: float = 0.8
    image_caption_rate: float = 0.5


class FallbackConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # None visits the finite configured plan, still bounded by runtime deadlines.
    max_attempts: int | None = Field(default=None, ge=1)
    chain: list[str] = Field(default_factory=lambda: ["fallback_parser", "preprocess_ocr", "disable_enhancers"])


class RuntimeConfig(BaseModel):
    model_config = ConfigDict(extra='forbid')
    timeout_s: float = Field(default=300, gt=0)
    attempt_timeout_s: float = Field(default=180, gt=0)
    memory_mb: int = Field(default=4096, gt=0)
    result_max_mb: int = Field(default=64, gt=0)


class ParserConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pdf: PdfAdapterConfig = Field(default_factory=PdfAdapterConfig)
    docx: OfficeAdapterConfig = Field(
        default_factory=lambda: OfficeAdapterConfig(primary="python_docx", fallback=["unstructured"])
    )
    pptx: OfficeAdapterConfig = Field(
        default_factory=lambda: OfficeAdapterConfig(primary="python_pptx", fallback=["unstructured"])
    )
    xlsx: OfficeAdapterConfig = Field(default_factory=lambda: OfficeAdapterConfig(primary="openpyxl"))
    validator: ValidatorConfig = Field(default_factory=ValidatorConfig)
    indexing: IndexingPolicy = Field(default_factory=IndexingPolicy)
    fallback: FallbackConfig = Field(default_factory=FallbackConfig)
    runtime: RuntimeConfig = Field(default_factory=RuntimeConfig)
    cache_enabled: bool = True
    cache_ttl_days: int = 30
    max_size_mb: int = 200
    max_pages: int = 1000


def default_config() -> ParserConfig:
    return ParserConfig()


def load_config(path: str | Path | None = None) -> ParserConfig:
    if path is None:
        return default_config()
    data: dict[str, Any] = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    parser = data.get("parser", data)
    adapters = parser.get("adapters", {})
    payload: dict[str, Any] = {}
    if "pdf" in adapters:
        payload["pdf"] = dict(adapters["pdf"])
        mineru_path = payload['pdf'].get('mineru_config_path')
        if mineru_path:
            payload['pdf']['mineru_config_path'] = str((Path(path).resolve().parent / mineru_path).resolve())
    if "docx" in adapters:
        payload["docx"] = adapters["docx"]
    if "pptx" in adapters:
        payload["pptx"] = adapters["pptx"]
    if "xlsx" in adapters:
        payload["xlsx"] = adapters["xlsx"]
    if "validator" in parser:
        th = parser["validator"].get("thresholds", parser["validator"])
        payload["validator"] = {**parser.get("validator", {}), **th}
    if "fallback" in parser:
        payload["fallback"] = parser["fallback"]
    if 'indexing' in parser:
        payload['indexing'] = parser['indexing']
    if 'runtime' in parser:
        payload['runtime'] = parser['runtime']
    cache = parser.get("cache") or {}
    sec = parser.get("security") or {}
    if "enabled" in cache:
        payload["cache_enabled"] = cache["enabled"]
    if "ttl_days" in cache:
        payload["cache_ttl_days"] = cache["ttl_days"]
    if "max_size_mb" in sec:
        payload["max_size_mb"] = sec["max_size_mb"]
    if "max_pages" in sec:
        payload["max_pages"] = sec["max_pages"]
    return ParserConfig.model_validate(payload)
