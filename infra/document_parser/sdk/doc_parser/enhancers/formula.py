from __future__ import annotations

import re
from copy import deepcopy
from typing import Any

from doc_parser.adapters.base import ParseOptions, PrecheckResult, RawDocument
from doc_parser.schema.document import FormulaElement, FormulaPayload, ParagraphElement, FootnoteElement
from doc_parser.util.content import element_text
from doc_parser.util.ids import IdSeq
from doc_parser.util.text import clean_text

INLINE_DOLLAR = re.compile(r"(?<!\$)\$([^\$\n]+)\$(?!\$)")
BLOCK_DOLLAR = re.compile(r"\$\$([\s\S]+?)\$\$")


def _fragment(el, start, end, eid):
    text = el.text[start:end]
    start += len(text) - len(text.lstrip())
    end -= len(text) - len(text.rstrip())
    if start >= end:
        return None
    spans = []
    for span in el.spans:
        left, right = max(start, span.start), min(end, span.end)
        if left < right:
            spans.append(span.model_copy(deep=True, update={
                'start': left - start, 'end': right - start, 'text': el.text[left:right],
            }))
    return el.model_copy(deep=True, update={'id': eid, 'text': el.text[start:end], 'spans': spans})


class FormulaEnhancer:
    name = "formula"

    def enabled(self, precheck: PrecheckResult, options: ParseOptions) -> bool:
        return options.enable_formula

    def apply(self, doc: RawDocument, ctx: dict[str, Any] | None = None) -> RawDocument:
        out = []
        ids = IdSeq(prefix="f")
        used = {el.id for el in doc.elements}
        split_children = {}

        def next_id():
            eid = ids.next()
            while eid in used:
                eid = ids.next()
            used.add(eid)
            return eid
        for el in doc.elements:
            if isinstance(el, FormulaElement):
                el.formula.latex = clean_text(el.formula.latex)
                out.append(el)
                continue
            if not isinstance(el, ParagraphElement):
                out.append(el)
                continue
            text = el.text
            blocks = list(BLOCK_DOLLAR.finditer(text))
            if blocks:
                output_start = len(out)
                last = 0
                first = True
                for m in blocks:
                    before = _fragment(el, last, m.start(), el.id if first else next_id())
                    if before is not None:
                        out.append(before)
                        first = False
                    out.append(
                        FormulaElement(
                            id=el.id if first else next_id(),
                            formula=FormulaPayload(latex=clean_text(m.group(1))),
                            **{name: deepcopy(getattr(el, name)) for name in
                               ('page', 'page_span', 'bbox', 'parent_id', 'path', 'source_ref')},
                        )
                    )
                    first = False
                    last = m.end()
                after = _fragment(el, last, len(text), next_id())
                if after is not None:
                    out.append(after)
                split_children[el.id] = out[output_start:]
                continue
            # keep inline dollars inside paragraph text; normalize spacing only
            el.text = INLINE_DOLLAR.sub(lambda m: f"${clean_text(m.group(1))}$", text)
            out.append(el)
        for el in out:
            if isinstance(el, FootnoteElement) and el.parent_id in split_children:
                marker = f'[^fn{el.marker}]'
                owner = next((part for part in split_children[el.parent_id] if marker in element_text(part)), None)
                if owner is not None:
                    el.parent_id = owner.id
                    el.path = list(owner.path)
                else:
                    doc.extra.setdefault('enhancer_warnings', []).append(
                        f'docx_footnote_review:reference_lost_after_formula:{el.marker}')
        doc.elements = out
        return doc
