import io
import os
from uuid import uuid4

import pytest
from infra.document_parser.publish_quality import PublicationQuality, scan_layout_quality


def test_localized_issues_count_once_and_coverage_failure_blocks():
    check = PublicationQuality()
    for index in range(20):
        check.add(str(index), 'content', ('page', str(index + 1)))
    reasons = ['PDF_OCR_LOW_CONFIDENCE', 'pdf_ocr_low_confidence:1', 'pdf_ocr_layout_review:1']
    assert check.assess(reasons)['accepted']
    assert check.assess(reasons)['affected_units'] == 1
    assert not check.assess([*reasons, 'PDF_PAGE_UNCOVERED'])['accepted']


def test_scanned_layout_notices_allow_publication_but_preserve_quality_gates():
    quality = PublicationQuality()
    quality.add('paragraph', '采购公告', ('page', '1'))
    reasons = ['PDF_OCR_LAYOUT_UNSTRUCTURED', 'pdf_ocr_layout_unstructured:1:windows',
               'PDF_OCR_LAYOUT_REVIEW', 'pdf_ocr_layout_review:1']
    assert not quality.assess(reasons)['accepted']
    result = scan_layout_quality(quality, reasons)
    assert result['accepted'] and result['affected_units'] == 0 and len(result['layout_notices']) == 2
    for blocking in ['PDF_PAGE_UNCOVERED', 'pdf_ocr_low_confidence:1',
                     'pdf_ocr_layout_review:2', 'pdf_ocr_layout_unstructured:1:grid']:
        assert not scan_layout_quality(quality, reasons + [blocking])['accepted']
    quality.add('damaged', 'text\ufffd', ('page', '1'))
    assert not scan_layout_quality(quality, reasons)['accepted']


@pytest.mark.parametrize('suffix', ['.txt', '.md', '.markdown'])
def test_text_threshold_and_masked_signature(tmp_path, suffix):
    from rag_api.ingestion.structured import parse_structured
    source = tmp_path / ('notes' + suffix)
    for count in [19, 20]:
        source.write_bytes(b'healthy\n' * (count-1) + b'value \xff')
        parsed = parse_structured(source, None, localized_quality=True)
        assert parsed['ready_for_indexing'] == (count == 20)
        assert parsed['publication_quality']['affected_units'] == 1
    source.write_text('签署日期：2024年□月18日', encoding='utf-8')
    parsed = parse_structured(source, None, localized_quality=True)
    assert parsed['ready_for_indexing']
    assert parsed['publication_quality']['masked_month_locations'] == ['1']
    assert '□月' in parsed['markdown']


@pytest.mark.integration
def test_one_uncached_formula_in_twenty_cells_publishes(authenticated, monkeypatch):
    import json

    import httpx
    from openpyxl import Workbook

    from rag_api.db import session_scope
    from rag_api.ingestion.service import process_job
    from rag_api.ingestion.storage import read_original
    from rag_api.models import DocumentVersion, FirstPublication
    from rag_api.retrieval.publication import finish_first_publications, prepare_upload_publications
    from rag_api.retrieval.service import build_index
    from rag_api.settings import RetrievalSettings, get_settings

    if not os.environ.get('RAG_TEST_RETRIEVAL') or not os.environ.get('RAG_TEST_DOCUMENT_PARSER_COMMAND'):
        pytest.skip('requires provisioned parser, embedding provider and isolated Qdrant')
    config = RetrievalSettings.model_validate_json(os.environ['RAG_TEST_RETRIEVAL'])
    config.collection = 'quality_' + uuid4().hex
    monkeypatch.setattr(get_settings(), 'retrieval', config)
    monkeypatch.setattr(get_settings(), 'document_parser_command', json.loads(os.environ['RAG_TEST_DOCUMENT_PARSER_COMMAND']))
    workbook = Workbook()
    for i in range(19):
        workbook.active.append([f'Warehouse policy {i}'])
    workbook.active.append(['=1+1'])
    data = io.BytesIO()
    workbook.save(data)
    owner = authenticated[0]['maintainer']
    kb = owner.post('/api/v1/knowledge-bases', json={'name': 'Localized publication'}).json()['id']
    upload = owner.post(f'/api/v1/knowledge-bases/{kb}/documents', files={'file': ('warehouse.xlsx', data.getvalue())},
                        headers={'Idempotency-Key': uuid4().hex}).json()
    process_job(upload['job_id'])
    version = upload['version_id']
    preview = owner.get(f'/api/v1/versions/{version}/chunks').json()['items']
    with session_scope() as db:
        key = db.get(DocumentVersion, version).original_key
    parsed = json.loads(read_original(key + '.parsed.' + preview[0]['location']['artifact_sha256'] + '.json'))
    quality = parsed['publication_quality']
    assert parsed['ready_for_indexing'] and (quality['affected_units'], quality['total_units']) == (1, 20)
    assert quality['affected_locations'] == ['Sheet!A20']
    prepare_upload_publications()
    with session_scope() as db:
        generation = db.get(FirstPublication, upload['document_id']).generation_id
    assert generation
    try:
        build_index(generation)
        finish_first_publications()
        assert owner.get(f"/api/v1/documents/{upload['document_id']}/publication").json()['version_id'] == version
    finally:
        with httpx.Client(base_url=config.qdrant_url, trust_env=False) as client:
            client.delete('/collections/' + config.collection).raise_for_status()
