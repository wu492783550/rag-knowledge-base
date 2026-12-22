from __future__ import annotations

import zipfile
from pathlib import Path

from doc_parser.errors import ParserError
from doc_parser.infra.config import ParserConfig

MAX_ZIP_FILES = 10_000
MAX_UNCOMPRESSED_RATIO = 100
MAX_UNCOMPRESSED_BYTES = 2 * 1024 * 1024 * 1024


def enforce_limits(path: str, config: ParserConfig, size_bytes: int, page_count: int | None) -> None:
    from doc_parser.infra.sandbox import assert_safe_path

    p = assert_safe_path(path)
    max_bytes = config.max_size_mb * 1024 * 1024
    if size_bytes > max_bytes:
        raise ParserError("TOO_LARGE", f"file {size_bytes} bytes exceeds {config.max_size_mb} MB")
    if page_count is not None and page_count > config.max_pages:
        raise ParserError("TOO_LARGE", f"{page_count} pages exceeds max_pages={config.max_pages}")
    if p.suffix.lower() in {".docx", ".pptx", ".xlsx"} or _is_zip(p):
        inspect_zip(p)


def _is_zip(path: Path) -> bool:
    with path.open("rb") as f:
        return f.read(4) == b"PK\x03\x04"


def inspect_zip(path: Path) -> None:
    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        raise ParserError("UNSUPPORTED", f"invalid zip container: {exc}") from exc
    with zf:
        names = zf.namelist()
        if len(names) > MAX_ZIP_FILES:
            raise ParserError("TOO_LARGE", "zip file count looks like a zip bomb")
        uncompressed = 0
        compressed = 0
        for info in zf.infolist():
            uncompressed += max(info.file_size, 0)
            compressed += max(info.compress_size, 1)
            name = info.filename.replace("\\", "/").lower()
            if name.endswith("vbaproject.bin") or "/macrosheets/" in name:
                raise ParserError("UNSUPPORTED", "Office macros are not allowed")
        if uncompressed > MAX_UNCOMPRESSED_BYTES:
            raise ParserError("TOO_LARGE", "uncompressed payload too large")
        if compressed and uncompressed / compressed > MAX_UNCOMPRESSED_RATIO and uncompressed > 50 * 1024 * 1024:
            raise ParserError("TOO_LARGE", "zip compression ratio looks like a zip bomb")
