"""Learning experiment, not production or retrieval-quality acceptance evidence."""
import argparse
from pathlib import Path

from rag_core.chunking import chunk_blocks, tokenizer
from rag_core.parsing import parse_document


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('document', type=Path)
    args = parser.parse_args()
    blocks = parse_document(args.document)
    for size in (256, 512, 1024):
        for overlap in (0, 64):
            chunks = chunk_blocks(blocks, max_tokens=size, overlap=overlap)
            tokens = sum(len(tokenizer().encode(c.text, disallowed_special=())) for c in chunks)
            print(f'limit={size} overlap={overlap} chunks={len(chunks)} stored_tokens={tokens}')
    print('Smaller limits produce more chunks; overlap repeats context and increases storage.')
    print('This uses the worker core on a local file; no production data or retrieval score is changed.')


if __name__ == '__main__':
    main()
