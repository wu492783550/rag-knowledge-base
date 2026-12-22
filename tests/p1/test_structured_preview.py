import hashlib
import json
import os
import time
from pathlib import Path
from uuid import uuid4

import pytest


def test_markdown_preview_preserves_clauses_and_source():
    from rag_api.ingestion.parser import parse_isolated

    data = '# 报销制度\n\n适用于外地出差：\n\n（一）住宿限额为 500 元。\n\n（二）交通按票据报销。'.encode()
    chunks = parse_isolated(
        data, 'travel.md', parser_version='structured-markdown-v5',
        chunker_version='structure-v4-512-0',
    )
    assert len(chunks) == 2
    assert all('适用于外地出差' in chunk['text'] for chunk in chunks)
    assert all(chunk['heading_path'] == ['报销制度'] for chunk in chunks)
    for chunk in chunks:
        provenance = chunk['location']
        assert provenance['source_sha256'] == hashlib.sha256(data).hexdigest()
        assert provenance['spans']


@pytest.mark.parametrize(('limit', 'size', 'lengths'), [
    (512, 513, [512, 1]),
    (4096, 4096, [4096]),
    (4096, 4097, [4096, 1]),
])
def test_structured_preview_uses_frozen_character_limit(limit, size, lengths):
    from rag_api.ingestion.parser import parse_isolated

    text = '文' * size
    chunks = parse_isolated(
        text.encode(), 'boundary.txt', parser_version='structured-markdown-v5',
        chunker_version=f'structure-v4-{limit}-0',
    )
    assert [len(chunk['text']) for chunk in chunks] == lengths
    assert ''.join(chunk['text'] for chunk in chunks) == text


def test_structured_parser_review_is_not_previewable():
    from rag_api.ingestion.parser import ParserFailure
    from rag_api.ingestion.structured import chunk_parsed

    with pytest.raises(ParserFailure, match='quality_review_required'):
        chunk_parsed({'code': 'QUALITY_REVIEW_REQUIRED'}, 'fingerprint', max_chars=4096)


def test_scan_review_pages_retain_all_valid_page_locations():
    from rag_api.ingestion.structured import pdf_review_pages

    reasons = ['pdf_ocr_layout_review:23', 'pdf_ocr_layout_review:2', 'pdf_ocr_layout_review:23',
               'pdf_ocr_layout_review:4', 'pdf_ocr_layout_review:3', 'pdf_ocr_layout_review:0',
               'pdf_page_unreadable:27:no_ocr_text', 'pdf_ocr_layout_review:unknown', 'other:9']
    assert pdf_review_pages(reasons) == {
        'pdf_ocr_layout_review': ['2', '3', '4', '23'], 'pdf_page_unreadable': ['27'],
    }


def test_scan_review_only_allows_known_ocr_issues():
    from infra.document_parser.parse_upload import is_pdf_ocr_review

    reasons = ['PDF_PAGE_UNCOVERED', 'pdf_page_unreadable:22:no_ocr_text', 'pdf_ocr_layout_unstructured:1']
    assert not is_pdf_ocr_review(reasons)
    assert is_pdf_ocr_review(reasons, allow_unreadable=True)
    assert not is_pdf_ocr_review([*reasons, 'PDF_PAGE_LOCATION_INVALID'], allow_unreadable=True)


@pytest.mark.integration
@pytest.mark.parametrize('format_name', ['docx', 'pptx', 'xlsx', 'pdf', 'continued_pdf'])
def test_document_parser_sdk_feeds_structured_ingestion(format_name):
    from scripts.document_parser_samples import FACT, continued_table_pdf, samples

    from rag_api.ingestion.parser import parse_isolated

    parser_python = os.environ.get('RAG_TEST_DOCUMENT_PARSER_PYTHON')
    if not parser_python:
        pytest.skip('Set RAG_TEST_DOCUMENT_PARSER_PYTHON to the Document Parser interpreter')
    command = [
        parser_python, '-B',
        str(Path(__file__).resolve().parents[2] / 'infra/document_parser/parse_upload.py'),
    ]
    if config := os.environ.get('RAG_TEST_DOCUMENT_PARSER_CONFIG'):
        command.extend(['--config', config])
    elif format_name in {'pdf', 'continued_pdf'}:
        pytest.skip('Set RAG_TEST_DOCUMENT_PARSER_CONFIG to the configured PDF runtime')

    continued = format_name == 'continued_pdf'
    data = continued_table_pdf() if continued else dict(samples())[format_name]
    artifacts = []
    chunks = parse_isolated(
        data, 'maintenance.pdf' if continued else f'maintenance.{format_name}',
        timeout=480, cpu_seconds=420,
        memory_bytes=6 * 1024**3, parser_version='structured-markdown-v5',
        chunker_version='structure-v4-4096-0-table-preview-v2' if continued else 'structure-v4-4096-0',
        parser_command=command, save_parsed=artifacts.append,
    )
    assert any(FACT in chunk['text'] for chunk in chunks)
    assert len(artifacts) == 1
    assert artifacts[0]['source_sha256'] == hashlib.sha256(data).hexdigest()
    assert any(chunk['location']['spans'] for chunk in chunks)
    if continued:
        _assert_continued_table(artifacts[0], [chunk['text'] for chunk in chunks],
                                [chunk['location'] for chunk in chunks])


def test_pptx_layout_review_preserves_text_and_marks_the_source():
    from rag_api.ingestion.parser import ParserFailure
    from rag_api.ingestion.structured import chunk_parsed

    markdown = '# Agent\n\nPlanning uses several distinct steps.'
    parsed = {
        'schema_version': '1.5', 'renderer_version': 'structured-markdown-v5',
        'source_sha256': 'source', 'ready_for_indexing': False, 'markdown': markdown,
        'review_reasons': ['IMAGE_OCR_LAYOUT_REVIEW', 'image_ocr_layout_review:e2'],
        'sources': [
            {'start': 0, 'end': 7, 'page': 7, 'element_id': 'e1'},
            {'start': 9, 'end': len(markdown), 'page': 7, 'element_id': 'e2'},
        ],
    }
    chunks = chunk_parsed(parsed, 'source', max_chars=4096, allow_pptx_review=True)
    assert 'Planning uses several distinct steps.' in chunks[0]['text']
    spans = chunks[0]['location']['spans']
    assert [span['page'] for span in spans if span.get('review_required')] == [7]
    parsed['review_reasons'].append('image_content_missing:e3')
    with pytest.raises(ParserFailure, match='quality_review_required'):
        chunk_parsed(parsed, 'source', max_chars=4096, allow_pptx_review=True)


def test_pptx_review_keeps_repeated_headings_bound_to_each_slide():
    from rag_api.ingestion.structured import chunk_parsed

    markdown = '# Agent\n\n# Agent'
    parsed = {
        'schema_version': '1.5', 'renderer_version': 'structured-markdown-v5',
        'source_sha256': 'source', 'ready_for_indexing': False, 'markdown': markdown,
        'review_reasons': ['image_ocr_layout_review:e2'],
        'sources': [
            {'start': 0, 'end': 7, 'page': 1, 'element_id': 'e1'},
            {'start': 9, 'end': 16, 'page': 2, 'element_id': 'e2'},
        ],
    }
    chunks = chunk_parsed(parsed, 'source', max_chars=4096, allow_pptx_review=True,
                          split_review_by_slide=True)
    assert [chunk['text'] for chunk in chunks] == ['# Agent', '# Agent']
    assert [[span['page'] for span in chunk['location']['spans']] for chunk in chunks] == [[1], [2]]


def test_pdf_table_review_preserves_preview_and_source_locations():
    from rag_api.ingestion.parser import ParserFailure
    from rag_api.ingestion.structured import chunk_parsed

    markdown = '正文内容。\n\n| 表头 |\n| --- |\n| 第一页数据 |\n\n| 表头 |\n| --- |\n| 第二页数据 |'
    first_table = markdown.index('|')
    second_table = markdown.rindex('\n\n') + 2
    parsed = {
        'schema_version': '1.5', 'renderer_version': 'structured-markdown-v5',
        'source_sha256': 'fingerprint', 'ready_for_indexing': False, 'markdown': markdown,
        'review_reasons': ['TABLE_HEADER_INFERRED', 'CROSS_PAGE_TABLE_REVIEW',
                           'table_header_inferred:e74', 'cross_page_table_review:e74:e75'],
        'sources': [
            {'start': 0, 'end': first_table - 2, 'page': 4, 'element_id': 'e1'},
            {'start': first_table, 'end': second_table - 2, 'page': 4, 'element_id': 'e74'},
            {'start': second_table, 'end': len(markdown), 'page': 5, 'element_id': 'e75'},
        ],
    }
    chunks = chunk_parsed(parsed, 'fingerprint', max_chars=4096, allow_table_review=True)
    assert '第一页数据' in ''.join(chunk['text'] for chunk in chunks)
    assert '第二页数据' in ''.join(chunk['text'] for chunk in chunks)
    assert {span['page'] for chunk in chunks for span in chunk['location']['spans']
            if span.get('table_review')} == {4, 5}
    with pytest.raises(ParserFailure, match='quality_review_required'):
        chunk_parsed(parsed, 'fingerprint', max_chars=4096)
    parsed['review_reasons'].append('pdf_ocr_failed:5')
    with pytest.raises(ParserFailure, match='quality_review_required'):
        chunk_parsed(parsed, 'fingerprint', max_chars=4096, allow_table_review=True)


def test_continued_pdf_table_renders_one_header_with_per_page_sources(monkeypatch):
    monkeypatch.syspath_prepend(str(Path('infra/document_parser/sdk').resolve()))
    from doc_parser.adapters.base import RawDocument
    from doc_parser.exporters.markdown import to_chunking_document
    from doc_parser.normalizer import normalize
    from doc_parser.schema.document import (
        Document,
        PageGeometry,
        ParseInfo,
        SourceInfo,
        SourceRef,
        TableElement,
        TablePayload,
    )

    raw = normalize(RawDocument(
        adapter='pdf_mineru', parser_version='4.2.1',
        page_geometry=[PageGeometry(page=p, width_pt=600, height_pt=800) for p in (1, 2)],
        elements=[
            TableElement(id='a', page=1, bbox=[40, 712, 360, 760],
                         source_ref=SourceRef(adapter='pdf_mineru', block_id='p1-table'),
                         table=TablePayload(caption='Table 1. Service intervals',
                                            headers=['Equipment', 'Interval'],
                                            rows=[['ZX-81', '30 days']])),
            TableElement(id='b', page=2, bbox=[40, 62, 360, 110],
                         source_ref=SourceRef(adapter='pdf_mineru', block_id='p2-table'),
                         table=TablePayload(caption='Table 1. Service intervals (continued)',
                                            headers=['Equipment', 'Interval'],
                                            rows=[['ZX-82', '60 days']])),
        ],
    ))
    doc = Document(doc_id='table', source=SourceInfo(path='table.pdf', file_type='pdf',
                   size=1, sha256='fingerprint'), elements=raw.elements,
                   parse_info=ParseInfo(adapter=raw.adapter, parser_version=raw.parser_version))
    result = to_chunking_document(doc, continuous_tables=True)
    assert result.markdown == ('Table 1. Service intervals\n\n'
                               '| Equipment | Interval |\n| --- | --- |\n'
                               '| ZX-81 | 30 days |\n| ZX-82 | 60 days |')
    assert [(span.page, span.source_ref.block_id, span.table_row_range) for span in result.sources] == [
        (1, 'p1-table', (0, 1)), (2, 'p2-table', (1, 2)),
    ]
    second = result.sources[1]
    assert result.markdown[second.start:second.end] == '| ZX-82 | 60 days |'


@pytest.mark.integration
def test_pdf_review_prevents_indexing_and_publication(authenticated, monkeypatch):
    from sqlalchemy import select

    from rag_api.db import session_scope
    from rag_api.ingestion import service
    from rag_api.models import Chunk, DocumentVersion, FirstPublication, IndexGeneration
    from rag_api.retrieval.publication import prepare_upload_publications

    client = authenticated[0]['maintainer']
    kb = client.post('/api/v1/knowledge-bases', json={'name': 'Review publication gate'}).json()['id']
    uploaded = client.post(f'/api/v1/knowledge-bases/{kb}/documents',
        files={'file': ('review.pdf', b'%PDF-test')}, headers={'Idempotency-Key': 'review-gate'})
    assert uploaded.status_code == 202, uploaded.text
    version_id = uploaded.json()['version_id']

    def parsed_fixture(*args, save_parsed, **kwargs):
        save_parsed({'ready_for_indexing': False})
        return [{'location': {'spans': [{'page': 2, 'table_review': True}]},
                 'text': 'Table entry', 'text_hash': '0' * 64, 'chunk_id': 'table-entry',
                 'ordinal': 0, 'heading_path': []}]

    monkeypatch.setattr(service, 'parse_isolated', parsed_fixture)
    job_id = uploaded.json()['job_id']
    service.process_job(job_id)
    assert client.get(f'/api/v1/jobs/{job_id}').json()['status'] == 'review_required'
    prepare_upload_publications()
    with session_scope() as db:
        assert db.get(FirstPublication, uploaded.json()['document_id']).generation_id is None
    index_path = f'/api/v1/versions/{version_id}/index-generations'
    assert client.post(index_path).status_code == 409

    # Simulate a version and index created by the old Worker before the gate.
    with session_scope() as db:
        version = db.get(DocumentVersion, version_id)
        assert db.scalar(select(Chunk.id).where(Chunk.version_id == version_id))
        version.status = 'preview_ready'
        old = IndexGeneration(workspace_id=version.workspace_id, version_id=version.id,
                              profile='old', status='ready')
        db.add(old)
        db.flush()
        generation_id = old.id
    assert client.post(index_path).status_code == 409
    document_id = uploaded.json()['document_id']
    assert client.put(f'/api/v1/documents/{document_id}/publication', json={
        'generation_id': generation_id, 'expected_generation_id': None,
    }).status_code == 409


def _assert_continued_table(parsed, texts, locations):
    expected = ('Table 1. Service intervals\n\n| Equipment | Interval |\n| --- | --- |\n'
                '| ZX-81 | 30 days |\n| ZX-82 | 60 days |')
    assert parsed['ready_for_indexing'] is True, parsed.get('review_reasons')
    assert parsed['markdown'] == expected
    assert '\n\n'.join(texts) == expected
    spans = [span for location in locations for span in location['spans']]
    assert [(span['page'], parsed['markdown'][span['start']:span['end']].splitlines()[-1])
            for span in spans] == [(1, '| ZX-81 | 30 days |'), (2, '| ZX-82 | 60 days |')]


@pytest.mark.integration
@pytest.mark.parametrize('format_name', [
    'md', 'docx', 'docx_single_row', 'docx_table_rows', 'pdf', 'continued_pdf', 'shifted_pdf', 'pptx', 'xlsx', 'review', 'pptx_review',
])
def test_new_upload_uses_frozen_structure_rule(authenticated, monkeypatch, format_name):
    from celery.contrib.testing.worker import start_worker

    from rag_api.db import session_scope
    from rag_api.ingestion.service import dispatch_outbox
    from rag_api.ingestion.storage import read_original
    from rag_api.ingestion.tasks import celery_app
    from rag_api.models import DocumentVersion
    from rag_api.settings import get_settings

    if format_name == 'md':
        filename = 'structure.md'
        original = '# 报销\n\n外地出差适用：\n\n（一）住宿 500 元。\n\n（二）交通按票据。'.encode()
        fact = '500 元'
    else:
        command = os.environ.get('RAG_TEST_DOCUMENT_PARSER_COMMAND')
        if not command:
            pytest.skip('Set RAG_TEST_DOCUMENT_PARSER_COMMAND to the provisioned parser runtime command')
        monkeypatch.setattr(get_settings(), 'document_parser_command', json.loads(command))
        from scripts.document_parser_samples import (
            FACT,
            continued_table_pdf,
            sample_workbook,
            samples,
        )

        fact = FACT
        if format_name == 'review':
            filename = 'review.xlsx'
            original = sample_workbook(missing_formula_result=True)
        elif format_name in ('continued_pdf', 'shifted_pdf'):
            filename = 'continued-table.pdf'
            original = continued_table_pdf(shift_second_divider=format_name == 'shifted_pdf')
        elif format_name == 'docx_single_row':
            import io

            from docx import Document

            filename = 'single-row.docx'
            word = Document()
            word.add_heading('Maintenance', level=1)
            cells = word.add_table(rows=1, cols=2).rows[0].cells
            cells[0].text = 'Notice'
            cells[1].text = FACT
            stream = io.BytesIO()
            word.save(stream)
            original = stream.getvalue()
        elif format_name == 'docx_table_rows':
            import io

            from docx import Document
            from docx.oxml import OxmlElement
            from docx.oxml.ns import qn

            filename = 'table-rows.docx'
            word = Document()
            word.add_heading('Maintenance', level=1)
            for table_rows, header in [
                ([(FACT, '30 days'), ('ZX-82', '60 days')], None),
                ([('Equipment', 'Interval'), ('ZX-83', '90 days')], '1'),
                ([('ZX-84', '120 days'), ('ZX-85', '150 days')], '0'),
            ]:
                table = word.add_table(rows=2, cols=2)
                for row, values in zip(table.rows, table_rows, strict=True):
                    for cell, value in zip(row.cells, values, strict=True):
                        cell.text = value
                if header is not None:
                    marker = OxmlElement('w:tblHeader')
                    marker.set(qn('w:val'), header)
                    table.rows[0]._tr.get_or_add_trPr().append(marker)
            table = word.add_table(rows=2, cols=2)
            table.cell(0, 0).merge(table.cell(1, 0)).text = 'Shared level'
            table.cell(0, 1).text = 'First condition'
            table.cell(1, 1).text = 'Second condition'
            stream = io.BytesIO()
            word.save(stream)
            original = stream.getvalue()
        elif format_name == 'pptx_review':
            import io

            from pptx import Presentation
            from pptx.util import Inches

            filename = 'table-review.pptx'
            slides = Presentation()
            slide = slides.slides.add_slide(slides.slide_layouts[5])
            slide.shapes.title.text = 'Service intervals'
            table = slide.shapes.add_table(2, 2, Inches(1), Inches(2), Inches(6), Inches(2)).table
            for i, row in enumerate((('Equipment', 'Interval'), (FACT, '30 days'))):
                for j, value in enumerate(row):
                    table.cell(i, j).text = value
            stream = io.BytesIO()
            slides.save(stream)
            original = stream.getvalue()
        else:
            filename = f'structure.{format_name}'
            original = dict(samples())[format_name]

    client = authenticated[0]['maintainer']
    kb = client.post('/api/v1/knowledge-bases', json={'name': 'Structured preview'}).json()
    uploaded = client.post(
        f"/api/v1/knowledge-bases/{kb['id']}/documents",
        files={'file': (filename, original)},
        headers={'Idempotency-Key': 'structured-preview'},
    )
    assert uploaded.status_code == 202, uploaded.text
    result = uploaded.json()
    with session_scope() as db:
        version = db.get(DocumentVersion, result['version_id'])
        expected = {'pdf': 'structure-v4-4096-0-pdf-scan-v7',
                    'continued_pdf': 'structure-v4-4096-0-pdf-scan-v7',
                    'shifted_pdf': 'structure-v4-4096-0-pdf-scan-v7',
                    'docx': 'structure-v4-4096-0-docx-v5',
                    'docx_single_row': 'structure-v4-4096-0-docx-v5',
                    'docx_table_rows': 'structure-v4-4096-0-docx-v5',
                    'pptx': 'structure-v4-4096-0-pptx-preview-v3',
                    'pptx_review': 'structure-v4-4096-0-pptx-preview-v3',
                    'xlsx': 'structure-v4-4096-0-xlsx-v2',
                    'review': 'structure-v4-4096-0-xlsx-v2'}
        assert version.parser_version == 'structured-markdown-v5'
        suffix = '-q6' if filename.lower().endswith('.pdf') else '-q5'
        assert version.chunker_version == expected.get(format_name, 'structure-v4-4096-0') + suffix
        original_key = version.original_key
    queue = f'preview-test-{uuid4().hex}'
    send_task = celery_app.send_task

    def send_to_preview_worker(name, *, args, **kwargs):
        if args == [result['job_id']]:
            kwargs['queue'] = queue
        return send_task(name, args=args, **kwargs)

    monkeypatch.setattr(celery_app, 'send_task', send_to_preview_worker)
    with start_worker(celery_app, perform_ping_check=False, pool='solo', queues=[queue]):
        assert dispatch_outbox() >= 1
        deadline = time.monotonic() + (480 if format_name == 'continued_pdf' else 20)
        while time.monotonic() < deadline:
            job = client.get(f"/api/v1/jobs/{result['job_id']}").json()
            if job['status'] in {'preview_ready', 'review_required', 'failed'}:
                break
            time.sleep(0.1)
    preview = client.get(f"/api/v1/versions/{result['version_id']}/chunks").json()
    if format_name == 'review':
        assert job['status'] == 'failed' and job['error_code'] == 'quality_review_required', job
        assert job['review_locations']['xlsx_formula_result_missing'] == ['Sheet!B2']
        assert not job['can_retry'] and not preview['items']
        clients, users = authenticated
        assert client.put(f"/api/v1/knowledge-bases/{kb['id']}/grants", json={'revision': client.get(f"/api/v1/knowledge-bases/{kb['id']}/grants").json()['revision'], 'grants': [
            {'subject_type': 'user', 'subject_id': users['maintainer'].id, 'access': 'maintain'},
            {'subject_type': 'user', 'subject_id': users['reader'].id, 'access': 'read'},
        ]}).status_code == 200
        viewed = clients['reader'].get(f"/api/v1/jobs/{result['job_id']}")
        assert viewed.status_code == 200 and viewed.json()['review_locations'] == {}
        return
    if format_name == 'shifted_pdf':
        assert job['status'] == 'review_required' and job['can_preview_review'], job
        assert client.post(f"/api/v1/versions/{result['version_id']}/index-generations").status_code == 409
        spans = [s for item in preview['items'] for s in item['location']['rag_source_v1']['spans']]
        assert {s['page'] for s in spans if s.get('table_review')} == {1, 2}
        assert all(not s.get('fragment_id') for s in spans)
        return
    if format_name == 'pptx_review':
        clients, users = authenticated
        assert job['status'] == 'review_required' and job['can_preview_review'], job
        review_url = f"/api/v1/versions/{result['version_id']}/review-items"
        review = client.get(review_url)
        assert review.status_code == 200, review.text
        item, = review.json()
        assert item['slide'] == 1 and item['reasons'] == ['table_header_inferred']
        assert 'Equipment' in item['excerpt'] and FACT in item['excerpt']
        assert item['has_image'] is False
        assert any(span.get('review_required') and span['page'] == 1 for row in preview['items']
                   for span in row['location']['rag_source_v1']['spans'])
        assert client.post(f"/api/v1/versions/{result['version_id']}/index-generations").status_code == 409
        assert client.put(f"/api/v1/knowledge-bases/{kb['id']}/grants", json={'revision': client.get(f"/api/v1/knowledge-bases/{kb['id']}/grants").json()['revision'], 'grants': [
            {'subject_type': 'user', 'subject_id': users['maintainer'].id, 'access': 'maintain'},
            {'subject_type': 'user', 'subject_id': users['reader'].id, 'access': 'read'},
        ]}).status_code == 200
        assert clients['reader'].get(f"/api/v1/versions/{result['version_id']}/chunks").status_code == 403
        assert clients['reader'].get(review_url).status_code == 403
    else:
        assert job['status'] == 'preview_ready', job
    if format_name == 'md':
        assert len(preview['items']) == 2
    assert any(fact in row['text'] for row in preview['items'])
    assert all(row['location']['rag_source_v1']['spans'] for row in preview['items'])
    digest = preview['items'][0]['location']['artifact_sha256']
    artifact = read_original(f'{original_key}.parsed.{digest}.json')
    assert hashlib.sha256(artifact).hexdigest() == digest
    parsed = json.loads(artifact)
    if format_name == 'docx_single_row':
        assert f'列1: Notice；列2: {FACT}' in parsed['markdown']
    if format_name == 'docx_table_rows':
        assert [
            parsed['markdown'][span['start']:span['end']]
            for span in parsed['sources'] if span['kind'] == 'table'
        ] == [
            f'列1: {FACT}；列2: 30 days\n\n列1: ZX-82；列2: 60 days',
            '| Equipment | Interval |\n| --- | --- |\n| ZX-83 | 90 days |',
            '列1: ZX-84；列2: 120 days\n\n列1: ZX-85；列2: 150 days',
            '列1: Shared level；列2: First condition\n\n列1: Shared level；列2: Second condition',
        ]
    for row in preview['items']:
        location = row['location']['rag_source_v1']
        assert location['source_sha256'] == hashlib.sha256(original).hexdigest()
        for span in location['spans']:
            assert parsed['markdown'][span['start']:span['end']].strip() in row['text']
    if format_name == 'pdf':
        assert any(span['page'] == 1 for row in preview['items']
                   for span in row['location']['rag_source_v1']['spans'])
    if format_name == 'continued_pdf':
        assert [[(c['page'], c['col'], c['is_header']) for c in s['table_cells']]
                for s in parsed['sources']] == [
                    [(p, 0, True), (p, 1, True), (p, 0, False), (p, 1, False)] for p in (1, 2)]
        _assert_continued_table(parsed, [row['text'] for row in preview['items']],
                                [row['location']['rag_source_v1'] for row in preview['items']])


@pytest.mark.integration
@pytest.mark.parametrize('choice', ['blank_pages', 'omitted_pages', 'generic_quality'])
def test_pdf_manual_review_reuses_chunks_and_queues_publication(authenticated, monkeypatch, choice):
    from sqlalchemy import select

    from rag_api.db import session_scope
    from rag_api.ingestion import service
    from rag_api.models import ChunkTerm, FirstPublication, ModelProfile
    from rag_api.retrieval.publication import _has_legacy_table_review

    clients, users = authenticated
    owner = clients['maintainer']
    with session_scope() as db:
        db.add(ModelProfile(workspace_id=users['maintainer'].workspace_id, purpose='generation',
                            endpoint='http://localhost:9000/v1', model='test', revision='v1', is_default=True))
    kb = owner.post('/api/v1/knowledge-bases', json={'name': 'PDF Review'}).json()['id']
    files = {'file': ('review.pdf', b'%PDF-test')}
    path = f'/api/v1/knowledge-bases/{kb}/documents'
    item = owner.post(path, files=files, data={'mode':'qa'}, headers={'Idempotency-Key':'initial'}).json()
    version, job_id = item['version_id'], item['job_id']
    def preview(*args, save_parsed, **kwargs):
        reasons = ['cross_page_table_review:e1:e2'] if choice == 'generic_quality' else ['pdf_page_unreadable:2:no_ocr_text']
        save_parsed({'ready_for_indexing':False, 'review_reasons':reasons})
        span = {'page':1, **({'table_review':True} if choice == 'generic_quality' else {})}
        return [dict(location={'spans':[span]}, text='Warranty lasts two years.',
                     text_hash='0'*64, chunk_id='warranty', ordinal=0, heading_path=[])]
    monkeypatch.setattr(service, 'parse_isolated', preview)
    service.process_job(job_id)
    endpoint = f'/api/v1/versions/{version}/pdf-review'
    decision = {'checked_text':True} if choice == 'generic_quality' else {'checked_text':True, choice:[2]}
    assert clients['reader'].post(endpoint, json=decision).status_code == 404
    if choice != 'generic_quality':
        assert owner.post(endpoint, json={'checked_text':True}).status_code == 422
    assert owner.get(f'/api/v1/jobs/{job_id}').json()['can_review_pdf']
    chunks = f'/api/v1/versions/{version}/chunks'
    chunk_id = owner.get(chunks).json()['items'][0]['id']
    if choice == 'generic_quality':
        with session_scope() as db:
            assert _has_legacy_table_review(db, version)
    assert owner.post(endpoint, json=decision).status_code == 202
    assert owner.post(endpoint, json=decision).status_code == 202
    monkeypatch.setattr(service, 'parse_isolated', lambda *a, **kw: pytest.fail('reparsed reviewed PDF'))
    monkeypatch.setattr(service, 'generate_pair', lambda *args: {'question':'How long?', 'answer':'two years'})
    service.process_job(job_id)
    state = owner.get(f'/api/v1/jobs/{job_id}').json()
    assert state['status'] == 'preview_ready'
    if choice == 'generic_quality':
        assert state['review_decision']['checked_text'] is True
        with session_scope() as db:
            assert not _has_legacy_table_review(db, version)
    else:
        assert state['review_decision'][choice] == [2]
    current = owner.get(chunks).json()['items'][0]
    assert current['id'] == chunk_id and current['location']['qa']['answer'] == 'two years'
    with session_scope() as db:
        assert db.scalar(select(ChunkTerm.chunk_id).where(ChunkTerm.chunk_id == chunk_id))
        assert db.get(FirstPublication, item['document_id']).status == 'pending'
    assert owner.post(path, files={'file':('review.pdf', b'%PDF-updated')},
                      headers={'Idempotency-Key':'updated'}).status_code == 202
    assert owner.post(endpoint, json=decision).status_code == 409


@pytest.mark.integration
def test_pptx_review_requires_complete_list_and_resumes_publication(authenticated, monkeypatch):
    import hashlib

    from rag_api.db import session_scope
    from rag_api.ingestion import service
    from rag_api.models import FirstPublication, IndexGeneration
    from rag_api.retrieval.publication import finish_first_publications, prepare_upload_publications
    from rag_api.settings import RetrievalSettings, get_settings

    monkeypatch.setattr(get_settings(), 'retrieval', RetrievalSettings(
        embedding_url='http://127.0.0.1:9000/v1', model='fixture', model_revision='v1',
        dimensions=4, max_tokens=4096, qdrant_url='http://127.0.0.1:56333', collection='pptx_review'))
    clients, _ = authenticated
    owner = clients['maintainer']
    kb = owner.post('/api/v1/knowledge-bases', json={'name':'Slides'}).json()['id']
    files = {'file': ('slides.pptx', b'fixture')}
    upload = owner.post(f'/api/v1/knowledge-bases/{kb}/documents', files=files, headers={'Idempotency-Key':'slides'}).json()
    job_id, version = upload['job_id'], upload['version_id']
    def preview(*args, save_parsed, **kwargs):
        reasons = ['table_header_inferred:e2','image_ocr_layout_review:e6']
        spans = [dict(element_id=e, page=page, kind='paragraph', start=0, end=5) for e,page in [('e2',2),('e6',6)]]
        save_parsed(dict(source_sha256=hashlib.sha256(b'fixture').hexdigest(), ready_for_indexing=False,
                         markdown='facts', review_reasons=reasons, sources=spans))
        return [dict(location={'spans':spans}, text='facts', text_hash='0'*64, chunk_id='facts', ordinal=0, heading_path=[])]
    monkeypatch.setattr(service, 'parse_isolated', preview)
    service.process_job(job_id)
    endpoint = f'/api/v1/versions/{version}/pptx-review'
    decision = {'checked_elements':['e6','e2']}
    assert owner.get(f'/api/v1/jobs/{job_id}').json()['can_review_pptx']
    assert clients['reader'].post(endpoint, json=decision).status_code == 404
    assert owner.post(endpoint, json={'checked_elements':['e2']}).status_code == 422
    assert owner.post(endpoint, json=decision).status_code == 202
    assert owner.post(endpoint, json=decision).status_code == 202
    service.process_job(job_id)
    assert owner.get(f'/api/v1/jobs/{job_id}').json()['reviewed_elements'] == ['e2','e6']
    prepare_upload_publications()
    with session_scope() as db:
        publication = db.get(FirstPublication, upload['document_id'])
        db.get(IndexGeneration, publication.generation_id).status = 'ready'
    finish_first_publications()
    assert owner.get(f"/api/v1/documents/{upload['document_id']}/publication").json()['version_id'] == version
