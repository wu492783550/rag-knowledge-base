"""Deterministic, UTF-8 safe token limits shared by workers and learning labs."""
import hashlib
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from rag_core.parsing import DocumentBlock

ENCODING = 'cl100k_base'
TOKENIZER_URL = 'https://openaipublic.blob.core.windows.net/encodings/cl100k_base.tiktoken'
TOKENIZER_SHA256 = '223921b76ee99bde995b7ff738513eef100fb51d18c93597a113bcffe865b2a7'
CHUNKER_VERSION = 'structure-cl100k-v1-512-64'


def cache_directory():
    return Path(__file__).resolve().parents[4] / '.local' / 'tiktoken'


@lru_cache
def tokenizer():
    import tiktoken
    cache = cache_directory()
    file = cache / hashlib.sha1(TOKENIZER_URL.encode()).hexdigest()
    if not file.exists() or hashlib.sha256(file.read_bytes()).hexdigest() != TOKENIZER_SHA256:
        raise ValueError('tokenizer_cache_missing')
    os.environ['TIKTOKEN_CACHE_DIR'] = str(cache)
    return tiktoken.get_encoding(ENCODING)


@dataclass(frozen=True)
class TextChunk:
    chunk_id: str
    ordinal: int
    text: str
    source: str
    location: str
    heading_path: tuple[str, ...]
    text_hash: str


def chunk_blocks(blocks: list[DocumentBlock], max_tokens=512, overlap=64, strategy='structure'):
    if max_tokens < 4 or not 0 <= overlap < max_tokens or strategy not in {'structure', 'fixed'}:
        raise ValueError('invalid_chunk_configuration')
    enc = tokenizer()
    chunks = []
    # Paragraph and heading boundaries come from the common parsing adapter.
    # Fixed mode deliberately ignores paragraph boundaries, retaining all source locations.
    groups = blocks
    if strategy == 'fixed' and blocks:
        groups = [DocumentBlock('|'.join(b.block_id for b in blocks), blocks[0].source,
                                '|'.join(b.location for b in blocks), (),
                                '\n\n'.join(b.text for b in blocks))]
    for block in groups:
        start = 0
        while start < len(block.text):
            # Search character boundaries; decoding sliced tokens can corrupt Chinese glyphs.
            low, high = start + 1, min(len(block.text), start + max_tokens * 8)
            end = low
            while low <= high:
                middle = (low + high) // 2
                if len(enc.encode(block.text[start:middle], disallowed_special=())) <= max_tokens:
                    end, low = middle, middle + 1
                else:
                    high = middle - 1
            text = block.text[start:end]
            digest = hashlib.sha256(text.encode()).hexdigest()
            identity = f'{CHUNKER_VERSION}:{strategy}:{max_tokens}:{overlap}:{block.block_id}:{start}:{digest}'
            chunks.append(TextChunk(hashlib.sha256(identity.encode()).hexdigest(), len(chunks),
                                    text, block.source, block.location, block.heading_path, digest))
            if end == len(block.text):
                break
            next_start = end
            while next_start > start + 1 and overlap:
                if len(enc.encode(block.text[next_start - 1:end], disallowed_special=())) > overlap:
                    break
                next_start -= 1
            start = next_start
    return chunks
