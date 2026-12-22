"""Read generic Word footnote parts using their XML and their own relationships."""
from __future__ import annotations

import re
from types import SimpleNamespace

from docx.oxml import parse_xml
from docx.oxml.ns import qn
from docx.opc.constants import RELATIONSHIP_TYPE as RT

from doc_parser.schema.document import FootnoteElement, SourceRef
from doc_parser.util.content import element_text


def extract_footnotes(document, ids, elements, warnings):
    from docx.table import Table
    from doc_parser.adapters.docx import _iter_blocks, _paragraph_content, _docx_table
    from doc_parser.exporters.tables import render_table

    owners = {}
    for element in elements:
        for fid in re.findall(r'\[\^fn([^\]]+)\]', element_text(element)):
            owners.setdefault(fid, element)
    parts = [rel.target_part for rel in document.part.rels.values() if rel.reltype == RT.FOOTNOTES and not rel.is_external]
    notes, seen = [], set()
    for part in parts:
        try:
            root = parse_xml(part.blob)
            if root.tag != qn('w:footnotes'):
                raise ValueError('unexpected note root')
            # Styles live on the main document; hyperlink/image relationships on the note part.
            story = SimpleNamespace(rels=part.rels, related_parts=part.related_parts,
                                    get_style=document.part.get_style, get_style_id=document.part.get_style_id)
            parent = SimpleNamespace(part=story)
            for note in root.findall(qn('w:footnote')):
                fid = note.get(qn('w:id'))
                if note.get(qn('w:type'), 'normal') != 'normal':
                    continue
                if fid is None or fid in seen:
                    warnings.append(f'docx_footnote_review:invalid_or_duplicate_id:{fid}')
                    continue
                seen.add(fid)
                texts, spans = [], []
                offset = 0
                for block in _iter_blocks(note, parent):
                    if isinstance(block, Table):
                        text, linked = render_table(_docx_table(block, warnings=warnings), records=True), []
                    else:
                        text, linked = _paragraph_content(block, warnings)
                    if not text:
                        continue
                    if texts:
                        offset += 1
                    spans.extend(span.model_copy(deep=True, update={'start': offset + span.start, 'end': offset + span.end})
                                 for span in linked)
                    texts.append(text)
                    offset += len(text)
                text = '\n'.join(texts)
                if not text.strip():
                    warnings.append(f'docx_footnote_review:empty:{fid}')
                if any(True for _ in note.iter(qn('a:blip'))):
                    warnings.append(f'docx_footnote_review:image:{fid}')
                owner = owners.get(fid)
                notes.append(FootnoteElement(id=ids.next(), text=text, marker=fid, spans=spans,
                    parent_id=owner.id if owner else None, path=list(owner.path) if owner else [],
                    source_ref=SourceRef(adapter='python_docx', block_id=f'footnote:{fid}')))
        except Exception as exc:
            warnings.append(f'docx_footnote_review:parse_failed:{type(exc).__name__}')
    for fid in owners.keys() - {note.marker for note in notes}:
        warnings.append(f'docx_footnote_review:missing:{fid}')
    return notes
