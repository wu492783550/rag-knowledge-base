"""Read scanned regions while preserving native text and explicit OCR provenance."""
import tempfile
from difflib import SequenceMatcher
from pathlib import Path

from doc_parser.adapters.base import ParseOptions, RawDocument
from doc_parser.errors import ParserError
from doc_parser.infra.storage import temporary_directory
from doc_parser.ocr.engine import recognize_image, layout_needs_review
from doc_parser.ocr.pdf_tables import crop_matches_evidence, locate_table_crop, match_table_lines
from doc_parser.schema.document import ParagraphElement, SourceRef
from doc_parser.util.content import element_text


def _normalized(text):
    return ''.join(text.split())


def _retry_sideways_scan(image_path, original, options):
    from PIL import Image

    best = original
    with Image.open(image_path) as scan:
        width, height = scan.size
        rotated_path = image_path.with_name('rotated.png')
        for direction in (Image.Transpose.ROTATE_90, Image.Transpose.ROTATE_270):
            with scan.transpose(direction) as rotated:
                rotated.save(rotated_path)
            candidate = recognize_image(str(rotated_path), options)
            if len(_normalized(candidate.text)) <= len(_normalized(best.text)):
                continue
            # Source boxes must refer to the unrotated PDF image region.
            for line in candidate.lines:
                if line.bbox is None:
                    continue
                left, top, right, bottom = line.bbox
                if direction == Image.Transpose.ROTATE_90:
                    line.bbox = [width - bottom, left, width - top, right]
                else:
                    line.bbox = [top, height - right, bottom, height - left]
            best = candidate
    return best


def _native_covers_region(page, region, known):
    import fitz
    words = [word for word in page.get_text('words')
             if region.contains(fitz.Point((word[0]+word[2])/2, (word[1]+word[3])/2))]
    if not words:
        return None
    text = ' '.join(word[4] for word in words)
    line_count = len({(word[5], word[6]) for word in words})
    height = max(word[3] for word in words) - min(word[1] for word in words)
    grouped = {}
    for word in words:
        grouped.setdefault((word[5], word[6]), []).append(word[4])
    native_lines = [_normalized(' '.join(parts)) for parts in grouped.values()]
    combined = ''.join(known)
    represented = sum(len(line) for line in native_lines if line in combined) / max(1, sum(map(len, native_lines)))
    if len(_normalized(text)) >= 80 and line_count >= 3 and height >= .2 * region.height and represented >= .95:
        return text
    return None


def _mark_image_text(existing, region, text):
    import fitz
    for el in existing:
        if el.type == 'image' and el.bbox:
            box = fitz.Rect(el.bbox)
            if box.get_area() and (box & region).get_area() >= .8 * box.get_area():
                el.image.ocr_text = text
                el.image.text_in_elements = True


def _parse_table_crop(page, crop, _options):
    import pymupdf

    from doc_parser.adapters.mineru_map import map_mineru_payload
    from doc_parser.adapters.pdf_mineru import _run_mineru_python

    with tempfile.TemporaryDirectory(dir=temporary_directory(), prefix='mineru_table_') as folder:
        path = Path(folder) / 'table.pdf'
        with pymupdf.open() as pdf:
            target = pdf.new_page(width=crop.width, height=crop.height)
            target.show_pdf_page(target.rect, page.parent, page.number, clip=crop)
            pdf.save(path)
        payload = _run_mineru_python(str(path), 'standard', page_count=1)
    tables = [element.table for element in map_mineru_payload(payload, '').elements if element.type == 'table']
    return tables[0] if len(tables) == 1 else None


def supplement_pdf_pages(raw: RawDocument, path: str, options: ParseOptions) -> RawDocument:
    if not options.enable_image_ocr:
        return raw
    import fitz
    warnings = raw.extra.setdefault('enhancer_warnings', [])
    used_ids = {el.id for el in raw.elements}
    crop_attempts = 0
    with fitz.open(path) as pdf:
        for page_index, page in enumerate(pdf):
            # Work on the in-memory page in the same unrotated frame as text
            # and normalized AST boxes. The input file is never saved/modified.
            if page.rotation:
                page.set_rotation(0)
            number = page_index + 1
            existing = [el for el in raw.elements if el.page == number]
            known = [_normalized(element_text(el)) for el in existing if el.type not in {'image', 'page_break'}]
            positioned_text = [(fitz.Rect(el.bbox), _normalized(element_text(el))) for el in existing
                               if el.bbox and el.type not in {'table', 'image', 'page_break', 'link'}]
            native_text = page.get_text().strip()
            regions = []
            for image in page.get_images(full=True):
                for rect in page.get_image_rects(image[0]):
                    rect = rect & page.rect
                    if rect.get_area() >= .15 * page.rect.get_area() and tuple(rect) not in [tuple(r) for r in regions]:
                        regions.append(rect)
            if native_text and not regions:
                if not any(known):
                    warnings.append(f'pdf_page_unreadable:{number}:native_text_not_extracted')
                continue
            if not regions:
                if any(known):
                    continue
                regions = [page.rect]
            additions = []
            for region_index, region in enumerate(regions):
                represented = _native_covers_region(page, region, known)
                if represented:
                    _mark_image_text(existing, region, represented)
                    continue
                pix = page.get_pixmap(dpi=options.ocr_dpi, colorspace=fitz.csGRAY, clip=region)
                if min(pix.samples, default=255) > 248:
                    warnings.append(f'pdf_blank_page:{number}')
                    continue
                try:
                    with tempfile.TemporaryDirectory(dir=temporary_directory(), prefix='page_ocr_') as td:
                        image_path = Path(td) / 'page.png'
                        pix.save(image_path)
                        result = recognize_image(str(image_path), options)
                        if options.rotate_empty_scan and raw.adapter == 'pdf_ocr' and not result.text.strip():
                            result = _retry_sideways_scan(image_path, result, options)
                    if not result.text.strip():
                        warnings.append(f'pdf_page_unreadable:{number}:no_ocr_text')
                        continue
                    _mark_image_text(existing, region, result.text)
                    scale = 72 / options.ocr_dpi
                    boxes = {index: fitz.Rect(line.bbox) * fitz.Matrix(scale, scale) +
                             (region.x0, region.y0, region.x0, region.y0)
                             for index, line in enumerate(result.lines) if line.bbox is not None}
                    consumed = set()
                    if options.scan_tables and raw.adapter == "pdf_ocr" and boxes:
                        from doc_parser.ocr.scan_tables import scan_region_tables
                        tables, consumed, issues = scan_region_tables(
                            page, region, boxes, result.lines, options, f"grid-p{number}-r{region_index}")
                        additions.extend(tables)
                        warnings.extend(issues)
                    for table in (el for el in existing if el.type == 'table' and el.bbox):
                        table_box = fitz.Rect(table.bbox)
                        if not table_box.get_area() or (table_box & region).get_area() < table_box.get_area() * .95:
                            continue
                        table_box += (-2, -2, 2, 2)
                        inside = [(index, result.lines[index], box) for index, box in boxes.items()
                                  if box.get_area() and (box & table_box).get_area() >= box.get_area() * .9]
                        if any(index in consumed or (line.confidence is not None and
                               line.confidence < options.ocr_min_confidence) for index, line, _ in inside):
                            continue
                        if raw.adapter == 'pdf_mineru' and options.mineru_tier != 'flash' and crop_attempts < 2:
                            candidate = locate_table_crop(table.table, inside, table_box & region)
                            if candidate:
                                crop, anchors, row_anchors = candidate
                                crop_attempts += 1
                                try:
                                    recovered = _parse_table_crop(page, crop, options)
                                except (ParserError, OSError, RuntimeError, ValueError):
                                    recovered = None
                                if recovered and crop_matches_evidence(recovered, anchors, row_anchors):
                                    if not recovered.caption:
                                        recovered.caption = table.table.caption
                                    table.table = recovered
                                    table.bbox = list(crop)
                                    if table.source_ref:
                                        table.source_ref = table.source_ref.model_copy(update={'parse_mode': 'table_crop'})
                                    inside = [(index, line, box) for index, line, box in inside
                                              if (box & crop).get_area() >= box.get_area() * .9]
                        matches = match_table_lines(table.table, inside)
                        if matches:
                            consumed.update(matches)
                            table.table.header_confirmed = True
                            raw.extra.setdefault('pdf_ocr_verified_tables', []).append(table.id)
                    for index, box in boxes.items():
                        text = _normalized(result.lines[index].text)
                        if text and box.get_area() and any(text in value and
                           (box & other).get_area() >= box.get_area() * .5 for other, value in positioned_text):
                            consumed.add(index)
                            continue
                        # Two engines may disagree on the transcription of one physical line.
                        # Keep the structured reading and flag the disagreement for review.
                        if len(text) >= 12 and box.get_area() and any(
                            (box & other).get_area() >= .8 * box.get_area()
                            and (box & other).get_area() >= .5 * other.get_area()
                            and len(text) * .8 <= len(value) <= len(text) * 1.25
                            and SequenceMatcher(None, text.casefold(), value.casefold(), autojunk=False).ratio() >= .9
                            for other, value in positioned_text
                        ):
                            consumed.add(index)
                            warning = f'pdf_ocr_text_disagreement:{number}'
                            if warning not in warnings:
                                warnings.append(warning)
                    pending = [(index, line) for index, line in enumerate(result.lines)
                               if index not in consumed and _normalized(line.text)]
                    if pending or not result.lines:
                        warnings.append(f'pdf_ocr_layout_unstructured:{number}:{result.engine}')
                    if pending and layout_needs_review(result.model_copy(update={'lines': [line for _, line in pending]})):
                        warnings.append(f'pdf_ocr_layout_review:{number}')
                    if any(line.confidence is not None and line.confidence < options.ocr_min_confidence for line in result.lines):
                        warnings.append(f'pdf_ocr_low_confidence:{number}')
                    # An entire scan page is replaced by its OCR lines; figures remain figures.
                    if region.get_area() >= .8 * page.rect.get_area():
                        for el in existing:
                            if el.type == 'image' and el.bbox and el in raw.elements:
                                box = fitz.Rect(el.bbox)
                                if box.get_area() >= .8 * page.rect.get_area():
                                    raw.elements.remove(el)
                    context = next((el.path for el in reversed(raw.elements) if el.page and el.page <= number and el.path), [])
                    for i, line in pending:
                        eid = f'ocr-p{number}-r{region_index}-{i}'
                        while eid in used_ids:
                            eid += '-ocr'
                        used_ids.add(eid)
                        bbox = list(boxes[i]) if i in boxes else None
                        additions.append(ParagraphElement(id=eid, text=line.text, page=number,
                            bbox=bbox, path=context,
                            source_ref=SourceRef(adapter=f'ocr_{result.engine}', block_id=f'page:{number}:region:{region_index}:line:{i}')))
                except ParserError as exc:
                    warnings.append(f'pdf_ocr_failed:{number}:{exc.code}')
            index = next((i for i, el in enumerate(raw.elements) if el.page and el.page > number), len(raw.elements))
            raw.elements[index:index] = additions
    return raw
