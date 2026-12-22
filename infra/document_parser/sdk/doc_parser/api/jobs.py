from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

from doc_parser.adapters.base import ParseOptions
from doc_parser.infra.config import ParserConfig, default_config
from doc_parser.orchestrator.pipeline import parse_file
from doc_parser.schema.document import Document


class JobStore:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path or Path.home() / ".cache" / "doc-parser" / "jobs.sqlite")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    status TEXT,
                    path TEXT,
                    error TEXT,
                    result TEXT,
                    created_at REAL,
                    updated_at REAL
                )"""
            )

    def create(self, path: str) -> str:
        job_id = str(uuid4())
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO jobs(id, status, path, error, result, created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
                (job_id, "pending", path, None, None, now, now),
            )
        return job_id

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            return dict(row) if row else None

    def set_running(self, job_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("UPDATE jobs SET status=?, updated_at=? WHERE id=?", ("running", time.time(), job_id))

    def set_result(self, job_id: str, doc: Document) -> None:
        with self._lock, self._connect() as conn:
            status = "failed" if doc.errors and not doc.elements else "passed"
            if doc.parse_info.fallback_chain and len(doc.parse_info.fallback_chain) > 1 and doc.elements:
                status = "degraded"
            conn.execute(
                "UPDATE jobs SET status=?, result=?, error=?, updated_at=? WHERE id=?",
                (status, doc.model_dump_json(by_alias=True), None, time.time(), job_id),
            )

    def set_error(self, job_id: str, message: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE jobs SET status=?, error=?, updated_at=? WHERE id=?",
                ("failed", message, time.time(), job_id),
            )


_STORE = JobStore()
_EXEC = threading.Semaphore(1)  # one heavy PDF/GPU job at a time


def submit_job(path: str, options: ParseOptions | None = None, config: ParserConfig | None = None) -> str:
    job_id = _STORE.create(path)
    options = options or ParseOptions()
    config = config or default_config()

    def _run() -> None:
        _STORE.set_running(job_id)
        with _EXEC:
            try:
                doc = parse_file(path, options=options, config=config)
                _STORE.set_result(job_id, doc)
            except Exception as exc:
                _STORE.set_error(job_id, str(exc))

    threading.Thread(target=_run, daemon=True).start()
    return job_id


def get_job(job_id: str) -> dict[str, Any] | None:
    row = _STORE.get(job_id)
    if not row:
        return None
    out = {
        "id": row["id"],
        "status": row["status"],
        "path": row["path"],
        "error": row["error"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    if row["result"]:
        out["result"] = json.loads(row["result"])
    return out
