from __future__ import annotations

import time
from pathlib import Path
from uuid import uuid4

from doc_parser.adapters.base import ParseOptions, PrecheckResult, RawDocument
from doc_parser.adapters.registry import default_registry
from doc_parser.enhancers import DEFAULT_ENHANCERS
from doc_parser.errors import EngineMissing, ParserError
from doc_parser.feedback.failure_queue import FailureQueue
from doc_parser.infra.cache import AstCache, cache_key
from doc_parser.infra.config import ParserConfig, default_config
from doc_parser.infra.hashing import stable_hash
from doc_parser.infra.isolated import run_isolated
from doc_parser.infra.security import enforce_limits
from doc_parser.infra.tracing import Trace
from doc_parser.normalizer import normalize
from doc_parser.orchestrator.job import Attempt, ParseJob
from doc_parser.precheck.detector import precheck
from doc_parser.schema.document import Document, ParseError, ParseInfo, SourceInfo
from doc_parser.validator.pdf_pages import coverage_issues
from doc_parser.validator.quality import evaluate

ENGINE_NAMES = {
    "mineru": "pdf_mineru",
    "docling": "pdf_docling",
    "ocr_paddle": "pdf_ocr",
    "ocr_native": "pdf_ocr",
    "pymupdf": "pdf_pymupdf",
    "python_docx": "python_docx",
    "python_pptx": "python_pptx",
    "openpyxl": "openpyxl",
    "unstructured": "unstructured",
}


class ParseNotImplemented(NotImplementedError):
    pass


def parse_file(
    path: str,
    options: ParseOptions | None = None,
    config: ParserConfig | None = None,
    *,
    use_cache: bool | None = None,
) -> Document:
    options = options or ParseOptions()
    config = config or default_config()
    started = time.perf_counter()
    job = ParseJob(job_id=str(uuid4()), path=path, status="running")
    trace = Trace(job.job_id)
    registry = default_registry()

    def remaining():
        return config.runtime.timeout_s - (time.perf_counter() - started)

    def isolated(function, payload):
        return run_isolated(__name__, function, payload,
            timeout_s=min(config.runtime.attempt_timeout_s, remaining()),
            memory_mb=config.runtime.memory_mb, result_max_mb=config.runtime.result_max_mb)

    with trace.span("precheck"):
        try:
            job.precheck = PrecheckResult.model_validate(isolated('_precheck_worker', {'path': path, 'options': options.model_dump()}))
        except ParserError as exc:
            return _fail(job, config, exc.code, exc.message, trace, started)
    pc = job.precheck
    assert pc is not None

    if pc.file_type == "unknown":
        return _fail(job, config, "UNSUPPORTED", f"unsupported or missing file: {path}", trace, started)

    try:
        enforce_limits(path, config, pc.size_bytes, pc.page_count)
    except ParserError as exc:
        return _fail(job, config, exc.code, exc.message, trace, started)

    if pc.encrypted:
        return _fail(job, config, "ENCRYPTED", "encrypted document", trace, started)

    options = options.model_copy(update={"page_count_hint": pc.page_count, "max_pages": config.max_pages, "max_size_mb": config.max_size_mb})

    basic_preview = pc.file_type == 'pdf' and _prefer_basic_preview(pc, options, config)
    config_payload = config.model_dump()
    if pc.file_type == 'pdf' and config.pdf.mineru_config_path:
        from doc_parser.infra.mineru_runtime import config_fingerprint
        config_payload['mineru_config_sha256'] = config_fingerprint(config.pdf.mineru_config_path)
    if basic_preview:
        config_payload['auto_pdf_route'] = 'basic-preview'
    cfg_hash = stable_hash(config_payload)
    key = cache_key(pc.sha256, cfg_hash, stable_hash(options.model_dump()))
    cache = AstCache(ttl_days=config.cache_ttl_days)
    cache_enabled = config.cache_enabled and (use_cache if use_cache is not None else True)
    if cache_enabled:
        hit = cache.get(key)
        if hit is not None:
            # Content is shared across paths; provenance belongs to this request.
            hit.source = SourceInfo(path=str(Path(path)), file_type=pc.file_type,
                                    size=pc.size_bytes, sha256=pc.sha256)
            return hit

    plan = _engine_plan(pc, options, config)
    best: tuple[Document, float] | None = None
    last_error: ParserError | None = None
    upgraded = False
    ran = 0

    for adapter_name, tier in plan:
        if config.fallback.max_attempts is not None and ran >= config.fallback.max_attempts:
            break
        adapter = registry.by_name(adapter_name)
        if adapter is None:
            continue
        if pc.file_type == 'pdf':
            # A later MinerU tier supersedes any earlier PDF result.
            best = None
        opts = options.model_copy(update={"mineru_tier": tier or options.mineru_tier})
        attempt_t0 = time.perf_counter()
        ran += 1
        try:
            with trace.span("parse", adapter=adapter_name, tier=tier):
                raw = RawDocument.model_validate(isolated('_attempt_worker', {
                    'adapter': adapter_name, 'path': path, 'options': opts.model_dump(),
                    'precheck': pc.model_dump(), 'config': config.model_dump(),
                }))
            doc = _to_document(raw, pc, path, job, int((time.perf_counter() - started) * 1000))
            doc.parse_info.indexing_policy = config.indexing.model_copy(deep=True)
            report = evaluate(doc, thresholds=config.validator)
            trace.log('quality_checked', adapter=adapter_name, passed=report.passed,
                      error_codes=[item['code'] for item in report.issues if item.get('severity') == 'error'])
            doc.parse_info.quality_thresholds = config.validator.model_dump()
            doc.parse_info.quality_score = report.score
            doc.parse_info.quality_status = 'passed' if report.passed else 'review_required'
            doc.parse_info.quality_issues = [i['code'] for i in report.issues if i.get('severity') == 'error']
            job.quality = report
            job.current = raw
            job.attempts.append(
                Attempt(
                    adapter=adapter_name,
                    params={"tier": tier},
                    duration_ms=int((time.perf_counter() - attempt_t0) * 1000),
                    quality_score=report.score,
                )
            )
            quick_preview = tier == 'basic' and basic_preview
            if quick_preview:
                if doc.metadata.page_count is None or doc.errors or coverage_issues(doc):
                    last_error = ParserError('PDF_PAGE_UNCOVERED', 'The Basic preview lacks verified physical page coverage')
                    continue
                from doc_parser.exporters import to_chunking_document
                try:
                    to_chunking_document(doc, allow_review=True)
                except ParserError as exc:
                    last_error = exc
                    continue
            if best is None or report.score > best[1]:
                best = (doc, report.score)
            if report.passed:
                job.status = "degraded" if upgraded or len(job.attempts) > 1 else "passed"
                if cache_enabled:
                    cache.put(key, doc)
                return doc
            policy_reviews = {'TABLE_HEADER_INFERRED', 'PDF_OCR_LAYOUT_UNSTRUCTURED', 'IMAGE_VLM_UNVERIFIED', 'PDF_MODEL_TEXT_UNVERIFIED'}
            if options.verify_table_cells:
                policy_reviews.update({'CROSS_PAGE_TABLE_REVIEW', 'PDF_TABLE_NUMERIC_CONFLICT'})
            error_codes = {i['code'] for i in report.issues if i.get('severity') == 'error'}
            if options.verify_table_cells and error_codes & {'CROSS_PAGE_TABLE_REVIEW', 'PDF_TABLE_NUMERIC_CONFLICT'}:
                policy_reviews.add('SPARSE_PDF_TEXT')
            if quick_preview or (error_codes and error_codes <= policy_reviews):
                job.status = 'degraded'
                if cache_enabled:
                    cache.put(key, doc)
                return doc
            if any(i.get("code") == "UPGRADE_TIER" for i in report.issues):
                upgraded = True
                continue
            upgraded = True
        except EngineMissing as exc:
            last_error = ParserError(exc.code, exc.message)
            job.attempts.append(Attempt(adapter=adapter_name, params={"tier": tier}, error=str(exc)))
            if adapter_name == "pdf_mineru":
                return _fail(job, config, exc.code, exc.message, trace, started)
            continue
        except ParserError as exc:
            last_error = exc
            job.attempts.append(Attempt(adapter=adapter_name, params={"tier": tier}, error=str(exc)))
            if exc.code in {'TIMEOUT', 'MEMORY_LIMIT', 'RESULT_TOO_LARGE', 'ISOLATION_FAILED'}:
                return _fail(job, config, exc.code, exc.message, trace, started)
            continue
        except Exception as exc:
            last_error = ParserError("ENGINE_FAILED", str(exc))
            job.attempts.append(Attempt(adapter=adapter_name, params={"tier": tier}, error=str(exc)))
            continue

    if best is not None:
        job.status = "degraded"
        doc = best[0]
        if cache_enabled:
            cache.put(key, doc)
        return doc

    code = last_error.code if last_error else "ENGINE_FAILED"
    msg = last_error.message if last_error else "all parse attempts failed"
    return _fail(job, config, code, msg, trace, started)


def _precheck_worker(payload):
    return precheck(payload['path'], ParseOptions.model_validate(payload['options'])).model_dump(mode='json')


def _attempt_worker(payload):
    options = ParseOptions.model_validate(payload['options'])
    pc = PrecheckResult.model_validate(payload['precheck'])
    config = ParserConfig.model_validate(payload['config'])
    adapter = default_registry().by_name(payload['adapter'])
    if adapter is None:
        raise ParserError('ENGINE_MISSING', 'Unknown adapter')
    from doc_parser.infra.mineru_runtime import mineru_config
    with mineru_config(config.pdf.mineru_config_path if adapter.name == 'pdf_mineru' else None):
        raw = adapter.parse(payload['path'], options)
    if adapter.name == 'pdf_mineru':
        from doc_parser.adapters.pdf_native_text import supplement_native_text
        raw = supplement_native_text(raw, payload['path'], continuous_tables=options.continuous_tables,
                                     verify_table_cells=options.verify_table_cells)
    raw = _augment_pdf_annots(raw, payload['path'], pc, config)
    if pc.file_type == 'pdf' and adapter.name != 'pdf_ocr':
        from doc_parser.ocr.pdf import supplement_pdf_pages
        with mineru_config(config.pdf.mineru_config_path if adapter.name == 'pdf_mineru' else None):
            raw = supplement_pdf_pages(raw, payload['path'], options)
    if options.verify_table_cells and pc.file_type == 'pdf':
        raw.extra['verify_table_cells'] = True
    raw = _enhance(raw, pc, options)
    # Verify each physical page while its original caption and header still exist.
    inspect_before_merge = options.continuous_tables and pc.file_type == 'pdf'
    if not inspect_before_merge:
        raw = normalize(raw)
    if pc.file_type == 'pdf':
        from doc_parser.validator.pdf_pages import inspect_source_pages
        raw = inspect_source_pages(raw, payload['path'])
    if inspect_before_merge:
        raw = normalize(raw)
    return raw.model_dump(mode='json')


def _prefer_basic_preview(pc: PrecheckResult, options: ParseOptions, config: ParserConfig) -> bool:
    return (
        options.latency_sensitive and options.mineru_tier == config.pdf.initial_tier == 'auto'
        and pc.layout_complexity == 'complex' and pc.has_text_layer is True
        and 'basic' in config.pdf.tier_chain
    )


def _engine_plan(pc: PrecheckResult, options: ParseOptions, config: ParserConfig) -> list[tuple[str, str | None]]:
    if pc.file_type == "pdf":
        if options.memory_recovery_ocr:
            if pc.supports_light_pdf and options.prefer_light_pdf and options.mineru_tier == 'auto':
                raise ParserError('MEMORY_LIMIT', 'Page OCR already reached the memory budget')
            return [('pdf_ocr', None)]
        if options.prefer_light_pdf and options.mineru_tier == 'auto' and pc.supports_light_pdf:
            return [('pdf_ocr', None)]
        from doc_parser.orchestrator.fallback import TIER_ORDER
        chain = list(config.pdf.tier_chain)
        if not chain:
            raise ParserError('INVALID_CONFIG', 'PDF tier_chain must contain at least one tier')
        if chain != [tier for tier in TIER_ORDER if tier in chain]:
            raise ParserError('INVALID_CONFIG', 'PDF tier_chain must contain unique MinerU tiers in ascending order')
        if options.mineru_tier != 'auto':
            start = options.mineru_tier
        elif config.pdf.initial_tier != 'auto':
            start = config.pdf.initial_tier
        elif _prefer_basic_preview(pc, options, config):
            start = 'basic'
        else:
            start = 'flash'
            if pc.layout_complexity == 'complex' or pc.has_text_layer is False:
                start = pc.suggested_tier if pc.suggested_tier in {'standard', 'advanced'} else 'standard'
            if start not in chain:
                eligible = [tier for tier in chain if TIER_ORDER.index(tier) > TIER_ORDER.index(start)]
                if not eligible:
                    raise ParserError('INVALID_CONFIG', f'PDF tier_chain has no tier at or above {start}')
                start = eligible[0]
        if start not in chain:
            raise ParserError('INVALID_CONFIG', f'Requested PDF tier {start} is not included in tier_chain')
        idx = chain.index(start)
        return [("pdf_mineru", tier) for tier in chain[idx:]]
    cfg = {
        "docx": config.docx,
        "pptx": config.pptx,
        "xlsx": config.xlsx,
    }[pc.file_type]
    plan = [(ENGINE_NAMES.get(cfg.primary, cfg.primary), None)]
    for fb in cfg.fallback:
        plan.append((ENGINE_NAMES.get(fb, fb), None))
    return plan


def _enhance(raw: RawDocument, pc: PrecheckResult, options: ParseOptions) -> RawDocument:
    applied = []
    for enh in DEFAULT_ENHANCERS:
        try:
            if enh.enabled(pc, options):
                raw = enh.apply(raw, {"options": options})
                applied.append(enh.name)
        except Exception as exc:
            raw.extra.setdefault('enhancer_warnings', []).append(f'enhancer_failed:{enh.name}:{type(exc).__name__}')
            continue
    raw.extra['applied_enhancers'] = applied
    return raw


def _augment_pdf_annots(raw: RawDocument, path: str, pc: PrecheckResult, config: ParserConfig) -> RawDocument:
    if pc.file_type != "pdf" or not config.pdf.pymupdf.extract_annots:
        return raw
    try:
        from doc_parser.adapters.pdf_pymupdf_util import extract_links, pymupdf_available

        if not pymupdf_available():
            return raw
        annots = extract_links(path)
    except Exception as exc:
        raw.extra.setdefault('enhancer_warnings', []).append(f'pdf_annotations_review:{type(exc).__name__}')
        return raw
    from doc_parser.schema.document import Link, LinkElement, SourceRef, TextSpan
    from doc_parser.util.links import classify_url

    standalone = []
    used = {el.id for el in raw.elements}
    for index, (page, bbox, uri) in enumerate(annots):
        attached = False
        candidates = []
        for el in raw.elements:
            if el.page != page or not el.bbox or el.type == 'link':
                continue
            if not _overlap(el.bbox, list(bbox)):
                continue
            text = getattr(el, "text", None)
            spans = getattr(el, "spans", None)
            if text is None or spans is None:
                continue
            area = max(0, bbox[2] - bbox[0]) * max(0, bbox[3] - bbox[1])
            overlap = max(0, min(el.bbox[2], bbox[2])-max(el.bbox[0], bbox[0])) * max(0, min(el.bbox[3], bbox[3])-max(el.bbox[1], bbox[1]))
            if area and overlap / area >= .8:
                candidates.append(el)
        if len(candidates) == 1:
            el = candidates[0]
            text, spans = el.text, el.spans
            if any(s.link and s.link.url == uri for s in spans):
                attached = True
            else:
                spans.append(
                    TextSpan(text=text, start=0, end=len(text),
                        link=Link(url=uri, kind=classify_url(uri), start=0, end=len(text)))
                )
                attached = True
        if not attached:
            eid = f'annot-p{page}-{index}'
            while eid in used:
                eid += '-link'
            used.add(eid)
            standalone.append(LinkElement(id=eid, page=page, bbox=list(bbox),
                link=Link(url=uri, kind=classify_url(uri)),
                source_ref=SourceRef(adapter='pdf_annots', block_id=f'page:{page}:annotation:{index}')))
            raw.extra.setdefault('unattached_annots', []).append({'page': page, 'bbox': list(bbox), 'url': uri})
    for annotation in standalone:
        position = next((i for i, el in enumerate(raw.elements) if el.page and el.page > annotation.page), len(raw.elements))
        raw.elements.insert(position, annotation)
    return raw


def _overlap(a: list[float], b: list[float]) -> bool:
    return max(0, min(a[2], b[2]) - max(a[0], b[0])) > 2 and max(0, min(a[3], b[3]) - max(a[1], b[1])) > 2


def _to_document(raw: RawDocument, pc: PrecheckResult, path: str, job: ParseJob, duration_ms: int) -> Document:
    warnings = list(pc.warnings)
    if raw.extra.get("dropped_annots"):
        warnings.append("dropped_annots")
    if raw.extra.get('unattached_annots'):
        warnings.append('unattached_annots')
    if raw.extra.get("windowed"):
        warnings.append("pdf_windowed")
    for w in raw.extra.get("enhancer_warnings") or []:
        warnings.append(str(w))
    chain = [f"{a.adapter}:{a.params.get('tier')}" for a in job.attempts] + [raw.adapter]
    meta = raw.metadata
    meta.page_count = meta.page_count or pc.page_count
    meta.language = meta.language or pc.language
    meta.headers = raw.headers or meta.headers
    meta.footers = raw.footers or meta.footers
    errors = list(job.errors)
    for we in raw.extra.get("window_errors") or []:
        errors.append(ParseError(code=str(we.get("code") or "ENGINE_FAILED"), message=str(we.get("message") or ""), severity="error"))
    return Document(
        doc_id=f"sha256:{pc.sha256}",
        source=SourceInfo(path=str(Path(path)), file_type=pc.file_type, size=pc.size_bytes, sha256=pc.sha256),
        metadata=meta,
        parse_info=ParseInfo(
            adapter=raw.adapter,
            parser_version=raw.parser_version,
            enhancers=raw.extra.get('applied_enhancers', []),
            fallback_chain=chain,
            warnings=warnings,
            duration_ms=duration_ms,
            mineru_tier=str(raw.extra.get("mineru_tier") or ""),
            pdf_blank_pages=raw.extra.get('pdf_blank_pages', []),
            pdf_model_text_review_pages=raw.extra.get('pdf_model_text_review_pages', []),
        ),
        page_geometry=raw.page_geometry,
        elements=raw.elements,
        errors=errors,
    )


def _fail(job: ParseJob, config: ParserConfig, code: str, message: str, trace: Trace, started: float) -> Document:
    job.status = "failed"
    job.errors.append(ParseError(code=code, message=message, severity="error"))
    pc = job.precheck
    doc = Document(
        doc_id=f"sha256:{(pc.sha256 if pc else job.job_id)}",
        source=SourceInfo(
            path=job.path,
            file_type=pc.file_type if pc else "unknown",
            size=pc.size_bytes if pc else 0,
            sha256=pc.sha256 if pc else "",
        ),
        parse_info=ParseInfo(
            adapter="none",
            parser_version="",
            fallback_chain=[a.adapter for a in job.attempts],
            warnings=pc.warnings if pc else [],
            duration_ms=int((time.perf_counter() - started) * 1000),
        ),
        errors=job.errors,
    )
    FailureQueue().enqueue(job, doc, code)
    return doc
