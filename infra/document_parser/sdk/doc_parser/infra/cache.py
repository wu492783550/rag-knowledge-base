from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from doc_parser.schema.document import Document
from doc_parser.schema.version import SCHEMA_VERSION
from doc_parser.infra.storage import data_directory
from doc_parser.infra.hashing import stable_hash

CACHE_REVISION = 'pdf-native-ocr-layout-v1'


class AstCache:
    def __init__(self, root: str | Path | None = None, ttl_days: int = 30) -> None:
        self.root = Path(root) if root is not None else data_directory() / 'ast'
        self.ttl = ttl_days * 86400

    def _path(self, key: str) -> Path:
        return self.root / f"{key}.json"

    def get(self, key: str) -> Document | None:
        path = self._path(key)
        if not path.is_file():
            return None
        if time.time() - path.stat().st_mtime > self.ttl:
            path.unlink(missing_ok=True)
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("schema_version") != SCHEMA_VERSION:
                return None
            return Document.model_validate(data)
        except Exception:
            return None

    def put(self, key: str, doc: Document) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        payload: dict[str, Any] = doc.model_dump(mode="json", by_alias=True)
        self._path(key).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def cache_key(sha256: str, config_hash: str, extra: str = "") -> str:
    variant = stable_hash({'config': config_hash, 'options': extra})
    return f"{sha256}_{SCHEMA_VERSION}_{CACHE_REVISION}_{variant}"
