from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel, Field

from doc_parser.adapters.base import ParseOptions
from doc_parser.errors import ParserError


class OcrLine(BaseModel):
    text: str
    bbox: list[float] | None = None
    confidence: float | None = None


class OcrResult(BaseModel):
    text: str
    engine: str
    language: str = ''
    lines: list[OcrLine] = Field(default_factory=list)


def layout_needs_review(result: OcrResult) -> bool:
    """Flag evidence of rows/columns; text OCR does not reconstruct their relations."""
    numeric_rows = sum(len(re.findall(r'\b[A-Za-z]*\d+(?:[.,]\d+)?[A-Za-z%]*\b', line.text)) >= 2
                       for line in result.lines)
    if numeric_rows >= 2:
        return True
    column_pairs = 0
    for i, left in enumerate(result.lines):
        if left.bbox is None:
            continue
        x0, y0, x1, y1 = left.bbox
        for right in result.lines[i+1:]:
            if right.bbox is None:
                continue
            a0, b0, a1, b1 = right.bbox
            overlap = min(y1, b1) - max(y0, b0)
            if overlap > .5 * max(1, min(y1-y0, b1-b0)) and (x1 < a0 or a1 < x0):
                column_pairs += 1
                if column_pairs >= 2:
                    return True
    return False


def _windows_ocr(path: str, options: ParseOptions, *, words=False) -> OcrResult:
    executable = shutil.which('powershell.exe') if os.name == 'nt' else None
    if not executable:
        raise ParserError('OCR_UNAVAILABLE', 'Windows OCR is unavailable on this platform')
    env = os.environ.copy()
    env['DOC_PARSER_OCR_WORDS'] = '1' if words else '0'
    env['DOC_PARSER_OCR_IMAGE'] = str(Path(path).resolve())
    env['DOC_PARSER_OCR_LANGUAGE'] = options.ocr_language
    command = Path(__file__).with_name('windows_ocr.ps1').read_text(encoding='utf-8')
    try:
        result = subprocess.run([executable, '-NoProfile', '-NonInteractive', '-Command', command],
            env=env, capture_output=True, timeout=options.ocr_timeout_s,
            creationflags=subprocess.CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired as exc:
        raise ParserError('OCR_TIMEOUT', 'Windows OCR deadline reached') from exc
    if result.returncode:
        raise ParserError('OCR_UNAVAILABLE', 'Windows OCR failed; check installed language and image support')
    return OcrResult.model_validate(json.loads(result.stdout.decode('utf-8-sig')))


def _polygon_bbox(polygon):
    if hasattr(polygon, 'tolist'):
        polygon = polygon.tolist()
    if not polygon:
        return None
    return [min(p[0] for p in polygon), min(p[1] for p in polygon),
            max(p[0] for p in polygon), max(p[1] for p in polygon)]


def paddle_result(result) -> OcrResult:
    lines = []
    for page in result:
        if page is None:
            continue
        if hasattr(page, 'json'):
            page = page.json
            page = json.loads(page) if isinstance(page, str) else page
        if isinstance(page, dict):
            page = page.get('res', page)
            texts = page.get('rec_texts', [])
            scores = page.get('rec_scores')
            polygons = page.get('rec_polys')
            if polygons is None:
                polygons = page.get('dt_polys')
            for i, text in enumerate(texts):
                lines.append(OcrLine(text=text,
                    bbox=_polygon_bbox(polygons[i]) if polygons is not None else None,
                    confidence=float(scores[i]) if scores is not None else None))
        else:
            for polygon, recognition in page:
                lines.append(OcrLine(text=str(recognition[0]), confidence=float(recognition[1]), bbox=_polygon_bbox(polygon)))
    return OcrResult(text='\n'.join(line.text for line in lines), lines=lines, engine='paddle')


def _paddle_ocr(path: str, options: ParseOptions) -> OcrResult:
    try:
        from paddleocr import PaddleOCR
    except ImportError as exc:
        raise ParserError('OCR_UNAVAILABLE', 'PaddleOCR and its runtime are not installed') from exc
    try:
        import importlib.metadata
        major = int(importlib.metadata.version('paddleocr').split('.')[0])
        if major >= 3:
            engine = PaddleOCR(lang='ch', use_doc_orientation_classify=False,
                              use_doc_unwarping=False, use_textline_orientation=True)
            return paddle_result(engine.predict(path))
        engine = PaddleOCR(use_angle_cls=True, lang='ch', show_log=False)
        return paddle_result(engine.ocr(path, cls=True))
    except Exception as exc:
        raise ParserError('OCR_FAILED', 'PaddleOCR recognition failed') from exc


@lru_cache(maxsize=1)
def _mineru_ocr_engine():
    from doc_parser.infra.mineru_runtime import mineru_config
    from mineru.model.ocr.pp_ocr_v6_onnx import PPOCRv6ONNX

    models = Path('/opt/document-parser/models/MinerU-4_models_onnx/OCR/paddleocr')
    with mineru_config('/opt/document-parser/mineru.yaml'):
        return PPOCRv6ONNX(
            det_model_path=str(models / 'ch_PP-OCRv6_tiny_det_infer.onnx'),
            rec_model_path=str(models / 'ch_PP-OCRv6_small_rec_infer.onnx'),
            device='cpu', intra_op_num_threads=2, drop_score=0.0, enable_merge_det_boxes=False,
        )


def recognize_image(path: str, options: ParseOptions | None = None, *, words=False) -> OcrResult:
    options = options or ParseOptions()
    if not Path(path).is_file():
        raise ParserError('OCR_IMAGE_MISSING', 'OCR image is missing')
    if options.ocr_backend == 'windows':
        return _windows_ocr(path, options, words=words)
    if options.ocr_backend == 'paddle':
        return _paddle_ocr(path, options)
    if os.name == 'nt':
        try:
            return _windows_ocr(path, options, words=words)
        except ParserError as exc:
            if exc.code == 'OCR_TIMEOUT':
                raise
    if os.name != 'nt' and Path('/opt/document-parser/models/MinerU-4_models_onnx').is_dir():
        try:
            import numpy as np
            from PIL import Image

            with Image.open(path) as image:
                pixels = np.asarray(image.convert('RGB'))[:, :, ::-1].copy()
            result = paddle_result(_mineru_ocr_engine().ocr(pixels))
            result.engine = 'mineru_ppocrv6_onnx'
            return result
        except Exception as exc:
            raise ParserError('OCR_FAILED', 'Bundled MinerU ONNX recognition failed') from exc
    return _paddle_ocr(path, options)
