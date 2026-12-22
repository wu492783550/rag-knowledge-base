import hashlib
import re

from rag_core.answers import normalize_cjk_spacing
from rag_core.retrieval import reciprocal_rank as fuse  # noqa: F401


def index_units(mode, text, location):
    if mode == 'parent_child':
        if 'imported_children' in location:
            return [child['text'] for child in location['imported_children']]
        return [text[start:start + 512] for start in range(0, len(text), 512)]
    if mode == 'qa':
        return [location['qa']['question']]
    return [text]


def terms(text):
    tokens = re.findall(r'[a-z0-9]+|[\u3400-\u9fff]+', normalize_cjk_spacing(text).lower())
    return {term for word in tokens for term in (
        [word[i:i + 2] for i in range(len(word) - 1)]
        if len(word) > 1 and '\u3400' <= word[0] <= '\u9fff' else [word]
    )}


def term_keys_v1(text):
    return {hashlib.sha256(token.encode()).digest() for token in terms(text)}
