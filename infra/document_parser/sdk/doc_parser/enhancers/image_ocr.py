from __future__ import annotations

import re
from typing import Any

from doc_parser.adapters.base import ParseOptions, PrecheckResult, RawDocument
from doc_parser.schema.document import ImageElement


class ImageOcrEnhancer:
    name = "image_ocr"

    def enabled(self, precheck: PrecheckResult, options: ParseOptions) -> bool:
        return options.enable_image_ocr

    def apply(self, doc: RawDocument, ctx: dict[str, Any] | None = None) -> RawDocument:
        if not any(isinstance(el, ImageElement) and not el.image.ocr_text and not el.image.is_decorative for el in doc.elements):
            return doc
        from doc_parser.ocr.engine import recognize_image, layout_needs_review
        options = (ctx or {}).get('options') or ParseOptions()
        for el in doc.elements:
            if not isinstance(el, ImageElement):
                continue
            if el.image.ocr_text or el.image.is_decorative:
                continue
            ref = el.image.ref
            if not ref or not _is_local_image(ref):
                continue
            try:
                result = recognize_image(ref, options)
                if result.text.strip():
                    text = result.text
                    if options.normalize_pptx_ocr and doc.adapter == 'python_pptx' and result.engine == 'windows':
                        text = re.sub(r'(?<=[\u3400-\u9fff])[ \t]+(?=[\u3400-\u9fff])', '', text)
                    el.image.ocr_text = text
                    if layout_needs_review(result):
                        doc.extra.setdefault('enhancer_warnings', []).append(f'image_ocr_layout_review:{el.id}')
                    doc.extra.setdefault('image_ocr', {})[el.id] = {'engine': result.engine, 'language': result.language}
                    scores = [line.confidence for line in result.lines if line.confidence is not None]
                    if scores and min(scores) < options.ocr_min_confidence:
                        doc.extra.setdefault('enhancer_warnings', []).append(f'image_ocr_low_confidence:{el.id}')
            except Exception as exc:
                doc.extra.setdefault("enhancer_warnings", []).append(f"image_ocr_failed:{el.id}:{getattr(exc, 'code', type(exc).__name__)}")
        return doc


def _is_local_image(ref: str) -> bool:
    from pathlib import Path

    p = Path(ref)
    return p.is_file() and p.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}


