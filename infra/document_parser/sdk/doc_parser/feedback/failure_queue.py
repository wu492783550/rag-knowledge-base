from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from doc_parser.orchestrator.job import ParseJob
from doc_parser.schema.document import Document
from doc_parser.infra.storage import data_directory


class FailureQueue:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else data_directory() / 'failures.sqlite'
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """CREATE TABLE IF NOT EXISTS failures (
                    job_id TEXT PRIMARY KEY,
                    path TEXT,
                    doc_id TEXT,
                    code TEXT,
                    payload TEXT,
                    status TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )"""
            )

    def enqueue(self, job: ParseJob, doc: Document | None, code: str) -> None:
        payload = {
            "precheck": job.precheck.model_dump() if job.precheck else None,
            "attempts": [a.model_dump() for a in job.attempts],
            "errors": [e.model_dump() for e in job.errors],
            "ast": doc.model_dump(mode="json", by_alias=True) if doc else None,
        }
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO failures(job_id, path, doc_id, code, payload, status) VALUES (?,?,?,?,?,?)",
                (
                    job.job_id,
                    job.path,
                    doc.doc_id if doc else "",
                    code,
                    json.dumps(payload, ensure_ascii=False),
                    "open",
                ),
            )

    def list_open(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT job_id, path, doc_id, code, status, created_at FROM failures WHERE status='open' ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def close(self, job_id: str) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE failures SET status='closed' WHERE job_id=?", (job_id,))
