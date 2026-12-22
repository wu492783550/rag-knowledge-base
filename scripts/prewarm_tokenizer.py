"""Explicit setup download; ingestion never downloads tokenizer data."""
import hashlib
import urllib.request

from rag_core.chunking import TOKENIZER_SHA256, TOKENIZER_URL, cache_directory

if __name__ == '__main__':
    data = urllib.request.urlopen(TOKENIZER_URL, timeout=60).read()
    if hashlib.sha256(data).hexdigest() != TOKENIZER_SHA256:
        raise SystemExit('tokenizer_checksum_mismatch')
    cache = cache_directory()
    cache.mkdir(parents=True, exist_ok=True)
    (cache / hashlib.sha1(TOKENIZER_URL.encode()).hexdigest()).write_bytes(data)
    print(f'Fixed cl100k_base tokenizer verified and cached at {cache}')
