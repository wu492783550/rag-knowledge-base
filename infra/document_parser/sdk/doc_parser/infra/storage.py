"""All parser-owned files have one explicit, configurable root."""
from __future__ import annotations

import hashlib
import base64
import binascii
import os
from pathlib import Path

from doc_parser.errors import ParserError


def data_directory() -> Path:
    return Path(os.environ.get('DOC_PARSER_DATA_DIR') or Path.cwd() / '.cache' / 'doc-parser').resolve()


def temporary_directory() -> Path:
    root = data_directory() / 'tmp'
    root.mkdir(parents=True, exist_ok=True)
    return root


def save_image(data: bytes, suffix: str) -> str:
    root = data_directory() / 'assets'
    root.mkdir(parents=True, exist_ok=True)
    suffix = suffix.lower() if suffix.lower() in {'.png', '.jpg', '.jpeg', '.webp', '.bmp', '.tiff', '.tif', '.gif'} else '.bin'
    path = root / (hashlib.sha256(data).hexdigest() + suffix)
    if not path.exists():
        path.write_bytes(data)
    return str(path)


def persist_payload_images(payload, root: Path) -> None:
    """Copy engine-owned image references before its temporary output is removed."""
    root = root.resolve()
    if isinstance(payload, list):
        for value in payload:
            persist_payload_images(value, root)
    elif isinstance(payload, dict):
        # Engine APIs may carry image bytes rather than filesystem references.
        # Materialize them before mapping so every consumer uses the same asset.
        for key in ('image_base64', 'image_url', 'image_path', 'img_path'):
            value = payload.get(key)
            if isinstance(value, str) and value.startswith('data:'):
                payload['image_path'] = _save_inline_image(value)
                for old_key in ('image_base64', 'image_url', 'img_path'):
                    payload.pop(old_key, None)
                break
        for key, value in list(payload.items()):
            if key in {'image_path', 'img_path'} and isinstance(value, str) and '://' not in value:
                path = Path(value)
                path = (path if path.is_absolute() else root / path).resolve()
                if path.is_relative_to(root) and path.is_file():
                    payload[key] = save_image(path.read_bytes(), path.suffix)
            elif isinstance(value, (dict, list)):
                persist_payload_images(value, root)


def _save_inline_image(value: str) -> str:
    suffixes = {'image/png': '.png', 'image/jpeg': '.jpg', 'image/webp': '.webp',
                'image/bmp': '.bmp', 'image/tiff': '.tiff', 'image/gif': '.gif'}
    header, separator, encoded = value.partition(',')
    suffix = suffixes.get(header.removeprefix('data:').removesuffix(';base64'))
    if not separator or not header.endswith(';base64') or not suffix:
        raise ParserError('IMAGE_ASSET_INVALID', 'Unsupported inline image encoding')
    try:
        data = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ParserError('IMAGE_ASSET_INVALID', 'Invalid inline image bytes') from exc
    if not data:
        raise ParserError('IMAGE_ASSET_INVALID', 'Empty inline image bytes')
    return save_image(data, suffix)
