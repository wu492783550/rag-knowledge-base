"""Put MinerU visual boxes into the PDF text/OCR coordinate frame."""
from doc_parser.schema.document import PageGeometry


def page_size(page):
    """Physical unrotated dimensions, including PDF /UserUnit scaling."""
    rect = page.rect
    return (float(rect.height), float(rect.width)) if page.rotation % 180 else (float(rect.width), float(rect.height))


def unrotate_box(page, bbox):
    import fitz
    width, height = page_size(page)
    # PyMuPDF's own derotation matrix uses unscaled crop dimensions.
    matrices = {0: fitz.Matrix(1, 0, 0, 1, 0, 0),
                90: fitz.Matrix(0, -1, 1, 0, 0, height),
                180: fitz.Matrix(-1, 0, 0, -1, width, height),
                270: fitz.Matrix(0, 1, -1, 0, width, 0)}
    return list(fitz.Rect(bbox) * matrices[page.rotation])


def unrotate_mineru(raw, path):
    import fitz
    source_geometry = {g.page: g for g in raw.page_geometry}
    with fitz.open(path) as pdf:
        for element in raw.elements:
            if element.page is None or element.bbox is None or not 1 <= element.page <= len(pdf):
                continue
            page = pdf[element.page - 1]
            geometry = source_geometry.get(element.page)
            if geometry and geometry.width_pt > 0 and geometry.height_pt > 0:
                sx, sy = page.rect.width / geometry.width_pt, page.rect.height / geometry.height_pt
            else:
                width, _ = page_size(page)
                sx = sy = width / page.cropbox.width
            visual_box = fitz.Rect(element.bbox) * fitz.Matrix(sx, sy)
            element.bbox = unrotate_box(page, visual_box)
        raw.page_geometry = [PageGeometry(page=i + 1, width_pt=page_size(page)[0],
            height_pt=page_size(page)[1], rotation=int(page.rotation)) for i, page in enumerate(pdf)]
    return raw
