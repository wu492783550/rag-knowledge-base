from __future__ import annotations

import json
import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from doc_parser.errors import ParserError

logger = logging.getLogger("doc_parser")


class Trace:
    def __init__(self, job_id: str) -> None:
        self.job_id = job_id
        self.spans: list[dict[str, Any]] = []

    def log(self, stage: str, **fields: Any) -> None:
        logger.info('%s', json.dumps({'component': 'document_parser', 'stage': stage,
                    'timestamp': datetime.now(UTC).isoformat(), **fields}, ensure_ascii=False))

    @contextmanager
    def span(self, name: str, **fields: Any) -> Iterator[dict[str, Any]]:
        started = time.perf_counter()
        record: dict[str, Any] = {"name": name, **fields}
        self.log(f'{name}_started', **fields)
        try:
            yield record
        except Exception as exc:
            record["error_code"] = exc.code if isinstance(exc, ParserError) else 'ENGINE_FAILED'
            raise
        finally:
            record["duration_ms"] = int((time.perf_counter() - started) * 1000)
            self.spans.append(record)
            self.log(f'{name}_finished', **record)
