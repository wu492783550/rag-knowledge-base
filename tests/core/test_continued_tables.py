import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[2] / 'infra' / 'document_parser' / 'sdk'))

from doc_parser.adapters import pdf_mineru
from doc_parser.adapters.base import ParseOptions, RawDocument
from doc_parser.infra.mineru_runtime import mineru_config
from doc_parser.normalizer.continued_tables import apply
from doc_parser.schema.document import (
    PageGeometry,
    ParagraphElement,
    SourceRef,
    TableElement,
    TablePayload,
)


def table(identifier, page, caption, rows, *, headers=None, bbox=None):
    return TableElement(
        id=identifier,
        page=page,
        bbox=bbox,
        source_ref=SourceRef(adapter='pdf_mineru', block_id=identifier),
        table=TablePayload(caption=caption, headers=headers or ['Name', 'Value'], rows=rows),
    )


def raw(*elements):
    return RawDocument(
        adapter='pdf_mineru',
        parser_version='4.2.1',
        page_geometry=[PageGeometry(page=page, width_pt=600, height_pt=800) for page in range(1, 5)],
        elements=list(elements),
    )


def test_single_page_table_is_unchanged():
    first = table('a', 1, 'Table 1', [['A', '1']])
    result = apply(raw(first))
    assert result.elements == [first]
    assert not result.extra.get('enhancer_warnings')


def test_two_page_table_merges_without_explicit_continued_caption():
    first = table('a', 1, 'Table 1', [['A', '1']], bbox=[40, 710, 360, 780])
    second = table('b', 2, 'Table 1', [['B', '2']], bbox=[40, 20, 360, 100])
    result = apply(raw(first, second))
    assert len(result.elements) == 1
    assert [[cell.text for cell in row] for row in result.elements[0].table.rows] == [['A', '1'], ['B', '2']]
    assert result.elements[0].page_span == (1, 2)
    assert [fragment.page for fragment in result.elements[0].table.fragments] == [1, 2]


def test_repeated_header_row_is_removed():
    first = table('a', 1, 'Table 1', [['A', '1']])
    second = table('b', 2, 'Table 1 (continued)', [['Name', 'Value'], ['B', '2']])
    result = apply(raw(first, second))
    assert len(result.elements) == 1
    assert [[cell.text for cell in row] for row in result.elements[0].table.rows] == [['A', '1'], ['B', '2']]


def test_different_column_count_stays_separate_with_review_warning():
    first = table('a', 1, 'Table 1', [['A', '1']])
    second = table('b', 2, 'Table 1 (continued)', [['B', '2', 'extra']])
    result = apply(raw(first, second))
    assert len(result.elements) == 2
    assert any(item.startswith('cross_page_table_review:') for item in result.extra['enhancer_warnings'])


def test_body_paragraph_separator_prevents_join():
    first = table('a', 1, 'Table 1', [['A', '1']])
    second = table('b', 2, 'Table 1 (continued)', [['B', '2']])
    result = apply(raw(first, ParagraphElement(id='p', page=2, text='正文', source_ref=SourceRef(adapter='pdf_mineru', block_id='p')), second))
    assert len(result.elements) == 3


def test_three_page_table_keeps_all_fragments_and_reindexes_rows():
    result = apply(raw(
        table('a', 1, 'Table 1', [['A', '1']]),
        table('b', 2, 'Table 1 (continued)', [['B', '2']]),
        table('c', 3, 'Table 1 (continued)', [['C', '3']]),
    ))
    merged = result.elements[0]
    assert len(result.elements) == 1
    assert [cell.row for row in merged.table.rows for cell in row] == [1, 1, 2, 2, 3, 3]
    assert [fragment.page for fragment in merged.table.fragments] == [1, 2, 3]


def test_merged_cells_can_be_joined_when_column_shape_matches():
    first = table('a', 1, 'Table 1', [[{'text': 'A', 'col': 0, 'colspan': 2}]])
    second = table('b', 2, 'Table 1 (continued)', [[{'text': 'B', 'col': 0}, {'text': '2', 'col': 1}]])
    result = apply(raw(first, second))
    assert len(result.elements) == 1
    assert len(result.elements[0].table.rows) == 2


def test_mineru_config_enables_table_merge_by_default(monkeypatch):
    monkeypatch.delenv('MINERU_TABLE_MERGE_ENABLE', raising=False)
    with mineru_config(None):
        assert os.environ['MINERU_TABLE_MERGE_ENABLE'] == '1'
    assert 'MINERU_TABLE_MERGE_ENABLE' not in os.environ


def test_pdf_adapter_passes_the_complete_pdf_to_mineru(monkeypatch):
    calls = []
    monkeypatch.setattr(pdf_mineru, 'mineru_available', lambda: True)
    monkeypatch.setattr(pdf_mineru, '_pdf_page_count', lambda path: 64)
    monkeypatch.setattr(pdf_mineru, '_mineru_version', lambda: 'test')
    monkeypatch.setattr(pdf_mineru, '_load_or_run_mineru',
                        lambda path, tier, **kwargs: calls.append((path, kwargs)) or
                        {'content_list': [{'type': 'text', 'page_idx': 0, 'text': 'ok'}]})
    monkeypatch.setattr('doc_parser.adapters.pdf_geometry.unrotate_mineru', lambda raw, path: raw)

    adapter = pdf_mineru.PdfMinerUAdapter()
    adapter.parse('whole.pdf', ParseOptions(continuous_tables=True))
    adapter.parse('whole.pdf', ParseOptions(continuous_tables=False))

    assert [call[0] for call in calls] == ['whole.pdf', 'whole.pdf']
    assert [call[1]['page_count'] for call in calls] == [64, 64]
    assert [call[1]['table_merge_enable'] for call in calls] == [True, False]
