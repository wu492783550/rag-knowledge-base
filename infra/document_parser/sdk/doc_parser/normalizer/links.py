from __future__ import annotations

from doc_parser.adapters.base import RawDocument
from doc_parser.schema.document import ParagraphElement, TextSpan
from doc_parser.util.links import absolutize, classify_url
from doc_parser.schema.document import Link
import re

URL_RE = re.compile(r"https?://[^\s)>\]]+", re.I)


def apply(raw: RawDocument, base_url: str | None = None) -> RawDocument:
    for el in raw.elements:
        spans = getattr(el, "spans", None) or []
        for sp in spans:
            if sp.link:
                sp.link.url = absolutize(sp.link.url, base_url)
                sp.link.kind = classify_url(sp.link.url)
        if isinstance(el, ParagraphElement) and not any(s.link for s in spans):
            extra = []
            for m in URL_RE.finditer(el.text):
                url = m.group(0)
                extra.append(
                    TextSpan(
                        text=url,
                        start=m.start(),
                        end=m.end(),
                        link=Link(url=url, kind="external", start=0, end=len(url)),
                    )
                )
            if extra:
                el.spans = list(spans) + extra
    for hf in list(raw.headers) + list(raw.footers):
        for lk in hf.links:
            lk.url = absolutize(lk.url, base_url)
            lk.kind = classify_url(lk.url)
    return raw
