from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from doc_parser.adapters.base import PrecheckResult, RawDocument
from doc_parser.schema.document import ParseError

JobStatus = Literal["pending", "running", "passed", "degraded", "failed"]


class Attempt(BaseModel):
    model_config = ConfigDict(extra="forbid")

    adapter: str
    params: dict[str, Any] = Field(default_factory=dict)
    duration_ms: int | None = None
    quality_score: float | None = None
    error: str | None = None


class QualityReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    score: float
    metrics: dict[str, float]
    issues: list[dict[str, Any]] = Field(default_factory=list)
    passed: bool
    used_weights: dict[str, float] = Field(default_factory=dict)


class ParseJob(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_id: str
    path: str
    precheck: PrecheckResult | None = None
    attempts: list[Attempt] = Field(default_factory=list)
    current: RawDocument | None = None
    quality: QualityReport | None = None
    status: JobStatus = "pending"
    errors: list[ParseError] = Field(default_factory=list)
