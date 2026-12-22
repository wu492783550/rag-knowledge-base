from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from doc_parser.feedback.review import apply_ops
from doc_parser.schema.document import Document, HeadingElement, ImageElement, TableElement


class EvalSet:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path or Path.home() / ".cache" / "doc-parser" / "eval.sqlite")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """CREATE TABLE IF NOT EXISTS samples (
                    doc_id TEXT PRIMARY KEY,
                    tags TEXT,
                    gold TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )"""
            )

    def add_gold(self, doc_id: str, gold: Document, tags: list[str] | None = None) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO samples(doc_id, tags, gold) VALUES (?,?,?)",
                (doc_id, json.dumps(tags or [], ensure_ascii=False), gold.model_dump_json(by_alias=True)),
            )

    def from_review(self, base: Document, ops: list[dict[str, Any]], tags: list[str] | None = None) -> Document:
        gold = apply_ops(base.model_copy(deep=True), ops)
        self.add_gold(base.doc_id, gold, tags=tags)
        return gold

    def list_ids(self) -> list[str]:
        with self._connect() as conn:
            rows = conn.execute("SELECT doc_id FROM samples ORDER BY created_at DESC").fetchall()
            return [r["doc_id"] for r in rows]

    def get(self, doc_id: str) -> Document | None:
        with self._connect() as conn:
            row = conn.execute("SELECT gold FROM samples WHERE doc_id=?", (doc_id,)).fetchone()
            if not row:
                return None
            return Document.model_validate_json(row["gold"])

    def evaluate_prediction(self, pred: Document) -> dict[str, Any]:
        gold = self.get(pred.doc_id)
        if gold is None:
            return {"matched": False, "reason": "no_gold"}
        return {
            "matched": True,
            "heading_f1": _f1(_heading_paths(gold), _heading_paths(pred)),
            "table_count_diff": abs(_count(gold, TableElement) - _count(pred, TableElement)),
            "caption_recall": _caption_recall(gold, pred),
        }


def _count(doc: Document, typ: type) -> int:
    return sum(1 for el in doc.elements if isinstance(el, typ))


def _heading_paths(doc: Document) -> set[str]:
    return {"/".join(el.path) for el in doc.elements if isinstance(el, HeadingElement)}


def _caption_recall(gold: Document, pred: Document) -> float:
    g = {el.id: (el.image.caption or "") for el in gold.elements if isinstance(el, ImageElement)}
    if not g:
        return 1.0
    p = {el.id: (el.image.caption or "") for el in pred.elements if isinstance(el, ImageElement)}
    hit = sum(1 for i, c in g.items() if c and p.get(i) == c)
    return hit / max(len([c for c in g.values() if c]), 1)


def _f1(a: set[str], b: set[str]) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    inter = len(a & b)
    precision = inter / len(b)
    recall = inter / len(a)
    if precision + recall == 0:
        return 0.0
    return 2 * precision * recall / (precision + recall)
