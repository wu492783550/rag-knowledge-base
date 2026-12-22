from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from doc_parser.adapters.base import ParseOptions
from doc_parser.api.jobs import get_job, submit_job
from doc_parser.infra.config import load_config
from doc_parser.orchestrator.pipeline import parse_file
from doc_parser.schema.version import SCHEMA_VERSION

try:
    from fastapi import FastAPI, File, Form, HTTPException, UploadFile
    from fastapi.responses import JSONResponse
except ImportError:  # pragma: no cover
    FastAPI = None  # type: ignore[misc, assignment]


MAX_SYNC_PAGES = 50


def create_app() -> "FastAPI":
    if FastAPI is None:
        raise ImportError("fastapi is required: pip install fastapi uvicorn python-multipart")

    app = FastAPI(title="doc-parser", version=SCHEMA_VERSION)

    @app.get("/health")
    def health() -> dict:
        return {"ok": True, "schema_version": SCHEMA_VERSION}

    @app.post("/v1/parse")
    async def parse_sync(
        file: UploadFile = File(...),
        tier: str = Form("auto"),
        async_mode: bool = Form(False),
        config_path: str | None = Form(None),
    ):
        suffix = Path(file.filename or "upload.bin").suffix
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            shutil.copyfileobj(file.file, tmp)
            path = tmp.name
        options = ParseOptions(mineru_tier=tier)  # type: ignore[arg-type]
        config = load_config(config_path) if config_path else None
        page_count = _page_hint(path)
        if async_mode or (page_count and page_count > MAX_SYNC_PAGES):
            job_id = submit_job(path, options=options, config=config)
            return JSONResponse({"mode": "async", "job_id": job_id}, status_code=202)
        doc = parse_file(path, options=options, config=config)
        return doc.model_dump(mode="json", by_alias=True)

    @app.post("/v1/jobs")
    async def create_job(file: UploadFile = File(...), tier: str = Form("auto")):
        suffix = Path(file.filename or "upload.bin").suffix
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            shutil.copyfileobj(file.file, tmp)
            path = tmp.name
        job_id = submit_job(path, options=ParseOptions(mineru_tier=tier))  # type: ignore[arg-type]
        return {"job_id": job_id}

    @app.get("/v1/jobs/{job_id}")
    def job_status(job_id: str):
        row = get_job(job_id)
        if not row:
            raise HTTPException(404, "job not found")
        return row

    return app


def _page_hint(path: str) -> int | None:
    try:
        import fitz

        doc = fitz.open(path)
        try:
            return doc.page_count
        finally:
            doc.close()
    except Exception:
        return None


app = create_app() if FastAPI is not None else None
