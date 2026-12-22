from __future__ import annotations

from typing import Any

from doc_parser.adapters.base import ParseOptions, PrecheckResult, RawDocument
from doc_parser.schema.document import ChartData, ChartElement, ImageElement


class ChartExtractEnhancer:
    name = "chart_extract"

    def enabled(self, precheck: PrecheckResult, options: ParseOptions) -> bool:
        return options.enable_chart_extract

    def apply(self, doc: RawDocument, ctx: dict[str, Any] | None = None) -> RawDocument:
        for el in doc.elements:
            if isinstance(el, ChartElement):
                if el.chart.data is None:
                    el.chart.data = ChartData()
                continue
            if not isinstance(el, ImageElement) or el.image.is_decorative:
                continue
            cap = (el.image.caption or "") + " " + (el.image.surrounding_text or "")
            if not _looks_like_chart(cap, el.image.ocr_text or ""):
                continue
            # A chart hint is not extracted chart content.
            if not el.image.vlm_description:
                doc.extra.setdefault('enhancer_warnings', []).append(f'image_chart_review:{el.id}')
            doc.extra.setdefault("suspected_charts", []).append(el.id)
        return doc


def _looks_like_chart(caption: str, ocr: str) -> bool:
    blob = f"{caption} {ocr}".lower()
    keys = ("图", "chart", "柱状", "折线", "饼图", "bar", "line chart", "pie")
    return any(k in blob for k in keys)
