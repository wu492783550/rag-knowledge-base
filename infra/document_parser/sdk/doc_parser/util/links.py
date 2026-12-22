from __future__ import annotations

from urllib.parse import urljoin

from doc_parser.schema.document import LinkKind


def classify_url(url: str) -> LinkKind:
    if not url:
        return "unknown"
    u = url.strip()
    low = u.lower()
    if low.startswith("mailto:"):
        return "mailto"
    if low.startswith(("http://", "https://")):
        return "external"
    if low.startswith("#") or low.startswith("internal:"):
        return "internal"
    if low.startswith("file:") or ":\\" in u[:3] or u.startswith("\\\\"):
        return "file"
    return "unknown"


def absolutize(url: str, base: str | None) -> str:
    if not url or not base:
        return url
    if classify_url(url) in {"external", "mailto"}:
        return url
    try:
        return urljoin(base, url)
    except Exception:
        return url
