from __future__ import annotations

import hashlib
from pathlib import Path

from doc_parser.adapters.base import ParseOptions, PrecheckResult
from doc_parser.schema.document import FileType, MinerUTier


def sha256_file(path: Path) -> tuple[str, int]:
    h = hashlib.sha256()
    size = 0
    with path.open("rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
            size += len(chunk)
    return h.hexdigest(), size


def sniff_file_type(path: Path) -> FileType:
    suffix = path.suffix.lower()
    with path.open("rb") as f:
        head = f.read(8)
    if head.startswith(b"%PDF"):
        return "pdf"
    if head.startswith(b"PK\x03\x04"):
        if suffix in {".pptx", ".xlsx", ".docx"}:
            return suffix[1:]  # type: ignore[return-value]
        return _sniff_zip_office(path) or "unknown"
    return {
        ".pdf": "pdf",
        ".docx": "docx",
        ".pptx": "pptx",
        ".xlsx": "xlsx",
    }.get(suffix, "unknown")


def _sniff_zip_office(path: Path) -> FileType | None:
    import zipfile

    try:
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
    except zipfile.BadZipFile:
        return None
    joined = "\n".join(names)
    if "word/document.xml" in joined:
        return "docx"
    if "ppt/presentation.xml" in joined:
        return "pptx"
    if "xl/workbook.xml" in joined:
        return "xlsx"
    return None


def suggest_tier(
    complexity: str | None,
    has_text_layer: bool | None,
    latency_sensitive: bool,
) -> MinerUTier:
    if complexity == "simple" and has_text_layer and latency_sensitive:
        return "flash"
    if complexity == "simple":
        return "basic"
    if complexity == "complex" or has_text_layer is False:
        return "standard"
    return "standard"


def precheck(path: str, options: ParseOptions | None = None) -> PrecheckResult:
    options = options or ParseOptions()
    p = Path(path)
    if not p.is_file():
        return PrecheckResult(file_type="unknown", warnings=["file_not_found"])
    digest, size = sha256_file(p)
    too_large = size > options.max_size_mb * 1024 * 1024
    file_type = sniff_file_type(p)
    result = PrecheckResult(
        file_type=file_type,
        too_large=too_large,
        size_bytes=size,
        sha256=digest,
        has_text_layer=True if file_type != "pdf" else None,
        layout_complexity="simple" if file_type != "pdf" else None,
    )
    if file_type == "pdf":
        try:
            from doc_parser.adapters.pdf_pymupdf_util import inspect_pdf, pymupdf_available

            if pymupdf_available():
                info = inspect_pdf(str(p), max_pages=options.max_pages, scan_pdf=options.scan_pdf)
                result.encrypted = info.encrypted
                result.has_text_layer = info.has_text_layer
                result.supports_light_pdf = info.supports_light_pdf
                result.scan_quality = info.scan_quality
                result.page_count = info.page_count
                result.language = info.language_hint
                result.layout_complexity = info.layout_complexity
                result.warnings.extend(info.warnings)
                if info.page_count > options.max_pages:
                    result.too_large = True
            else:
                result.warnings.append("pymupdf_missing_pdf_precheck_limited")
        except Exception as exc:
            result.warnings.append(f"pdf_inspect_failed:{exc}")
    result.suggested_tier = suggest_tier(
        result.layout_complexity or "medium",
        result.has_text_layer,
        options.latency_sensitive,
    )
    result.doc_kind = {
        "pdf": "report",
        "docx": "report",
        "pptx": "slides",
        "xlsx": "spreadsheet",
    }.get(file_type)
    return result
