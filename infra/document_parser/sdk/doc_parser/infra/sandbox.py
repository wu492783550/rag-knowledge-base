from __future__ import annotations

import os
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from doc_parser.errors import ParserError


@contextmanager
def parse_workdir(label: str = "docparse") -> Iterator[Path]:
    """Isolated temp workdir for engine side-effects; cleans up on exit."""
    td = tempfile.TemporaryDirectory(prefix=f"{label}_")
    try:
        root = Path(td.name)
        # Soft isolation: engines inherit cwd; we only guarantee a disposable dir.
        old = os.getcwd()
        os.chdir(root)
        try:
            yield root
        finally:
            os.chdir(old)
    finally:
        td.cleanup()


def assert_safe_path(path: str, allowed_roots: list[str] | None = None) -> Path:
    p = Path(path).resolve()
    if not p.is_file():
        raise ParserError("UNSUPPORTED", f"not a file: {path}")
    if allowed_roots:
        roots = [Path(r).resolve() for r in allowed_roots]
        if not any(str(p).startswith(str(r)) for r in roots):
            raise ParserError("UNSUPPORTED", "path outside allowed roots")
    return p
