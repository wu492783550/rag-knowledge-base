from __future__ import annotations

from typing import Any

from doc_parser.adapters.base import ParseOptions, PrecheckResult, RawDocument
from doc_parser.schema.document import ImageElement, ParagraphElement
import re

CAP_RE = re.compile(r"^(图|表|figure|table)\s*[\d一二三四五六七八九十]+", re.I)


class ImageCaptionEnhancer:
    name = "image_caption"

    def enabled(self, precheck: PrecheckResult, options: ParseOptions) -> bool:
        return True

    def apply(self, doc: RawDocument, ctx: dict[str, Any] | None = None) -> RawDocument:
        els = doc.elements
        for i, el in enumerate(els):
            if not isinstance(el, ImageElement):
                continue
            if el.image.caption:
                continue
            for j in (i + 1, i - 1):
                if 0 <= j < len(els) and isinstance(els[j], ParagraphElement):
                    t = els[j].text
                    if CAP_RE.search(t) and len(t) < 120:
                        el.image.caption = t
                        el.image.surrounding_text = t
                        break
        return doc
