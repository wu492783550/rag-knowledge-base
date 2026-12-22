"""Select an explicit MinerU deployment configuration inside a parsing worker."""
import hashlib
import os
from contextlib import contextmanager
from pathlib import Path

from doc_parser.errors import ParserError


def config_fingerprint(path):
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError as exc:
        raise ParserError('INVALID_CONFIG', 'Cannot read the selected MinerU configuration') from exc


@contextmanager
def mineru_config(path):
    previous_table_merge = os.environ.get('MINERU_TABLE_MERGE_ENABLE')
    if path is None:
        os.environ.setdefault('MINERU_TABLE_MERGE_ENABLE', '1')
        try:
            yield
        finally:
            if previous_table_merge is None:
                os.environ.pop('MINERU_TABLE_MERGE_ENABLE', None)
            else:
                os.environ['MINERU_TABLE_MERGE_ENABLE'] = previous_table_merge
        return
    selected = Path(path).resolve()
    if not selected.is_file():
        raise ParserError('INVALID_CONFIG', f'MinerU configuration is not a file: {selected}')
    previous = os.environ.get('MINERU_CONFIG')
    os.environ['MINERU_CONFIG'] = str(selected)
    os.environ.setdefault('MINERU_TABLE_MERGE_ENABLE', '1')
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop('MINERU_CONFIG', None)
        else:
            os.environ['MINERU_CONFIG'] = previous
        if previous_table_merge is None:
            os.environ.pop('MINERU_TABLE_MERGE_ENABLE', None)
        else:
            os.environ['MINERU_TABLE_MERGE_ENABLE'] = previous_table_merge
