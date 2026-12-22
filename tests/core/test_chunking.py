import pytest

from rag_core.parsing import DocumentBlock


def test_word_articles_do_not_inherit_the_previous_articles_introduction():
    from rag_api.ingestion.structured import _split_long
    from rag_core.adaptive_structure import split_adaptive
    from rag_core.structure_splitter import split_structured

    introduction = '第八条 温测系统应具备以下功能：'
    text = '\n\n'.join([
        introduction, '（一）连续监测。', '（二）定时记录。', '（三）超限报警。',
        '第九条 设备使用前应验证。', '（一）准备验证方案。', '（二）保存验证报告。',
    ])
    result = split_adaptive(text, max_chars=4096, split_long=_split_long,
                            split_structured=split_structured, isolate_articles=True)
    assert [chunk.split('（', 1)[1] for chunk in result.chunks if introduction in chunk] == [
        '一）连续监测。', '二）定时记录。', '三）超限报警。',
    ]
    assert any('第九条' in chunk for chunk in result.chunks)
    assert any('保存验证报告' in chunk for chunk in result.chunks)


def test_chinese_chunks_preserve_text_provenance_and_stable_ids():
    from rag_core.chunking import chunk_blocks, tokenizer
    text = '型号 X-200，额定功率 5 kW。知识库权限必须检查。' * 70
    blocks = [DocumentBlock('b1', '规格.md', 'line:3', ('设备',), text)]
    chunks = chunk_blocks(blocks, max_tokens=64, overlap=8)
    assert len(chunks) > 1
    assert all(len(tokenizer().encode(c.text)) <= 64 for c in chunks)
    assert all(c.source == '规格.md' and c.location == 'line:3' for c in chunks)
    assert all(c.heading_path == ('设备',) for c in chunks)
    assert chunks == chunk_blocks(blocks, max_tokens=64, overlap=8)
    # Every character survives, including Chinese token byte boundaries.
    assert all(char != '\ufffd' for c in chunks for char in c.text)
    no_overlap = chunk_blocks(blocks, max_tokens=64, overlap=0)
    assert ''.join(c.text for c in no_overlap) == text


def test_structure_and_fixed_share_limits_but_structure_keeps_heading_boundaries():
    from rag_core.chunking import chunk_blocks
    blocks = [DocumentBlock(str(i), 'a.md', f'line:{i}', (str(i),), '表头 | 单位\nA | kW')
              for i in range(3)]
    assert len(chunk_blocks(blocks)) == 3
    assert len(chunk_blocks(blocks, strategy='fixed')) >= 1


def test_missing_tokenizer_cache_fails_closed(tmp_path, monkeypatch):
    from rag_core import chunking
    chunking.tokenizer.cache_clear()
    monkeypatch.setattr(chunking, 'cache_directory', lambda: tmp_path)
    with pytest.raises(ValueError, match='tokenizer_cache_missing'):
        chunking.tokenizer()
    chunking.tokenizer.cache_clear()
