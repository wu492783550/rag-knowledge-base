"""Read review items and original embedded pictures for an authorized PPTX version."""
import hashlib
import json
import posixpath
import re
from io import BytesIO
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import HTTPException
from infra.document_parser.parse_upload import PPTX_REVIEW_REASONS

from rag_api.ingestion.storage import read_original

_NS = {
    'p': 'http://schemas.openxmlformats.org/presentationml/2006/main',
    'a': 'http://schemas.openxmlformats.org/drawingml/2006/main',
    'r': 'http://schemas.openxmlformats.org/officeDocument/2006/relationships',
}
_SHAPE = re.compile(r'slide([1-9][0-9]*)-([0-9]+)')
_PICTURES = {
    '.png': ('image/png', b'\x89PNG\r\n\x1a\n'),
    '.jpg': ('image/jpeg', b'\xff\xd8\xff'),
    '.jpeg': ('image/jpeg', b'\xff\xd8\xff'),
    '.gif': ('image/gif', b'GIF8'),
}


def _checked_object(key, digest):
    try:
        data = read_original(key)
    except (BotoCoreError, ClientError, ValueError) as exc:
        raise HTTPException(503, detail='provider_unavailable') from exc
    if hashlib.sha256(data).hexdigest() != digest:
        raise HTTPException(503, detail='provider_unavailable')
    return data


def read_review_items(original_key, artifact_hash, content_hash, *, require_complete=False):
    data = _checked_object(f'{original_key}.parsed.{artifact_hash}.json', artifact_hash)
    parsed = json.loads(data)
    if parsed['source_sha256'] != content_hash:
        raise HTTPException(503, detail='provider_unavailable')
    reasons = {}
    for value in parsed['review_reasons']:
        kind, _, element = value.partition(':')
        if element and kind in PPTX_REVIEW_REASONS:
            reasons.setdefault(element, []).append(kind)
    items = []
    for source in parsed['sources']:
        element = source['element_id']
        if element not in reasons:
            continue
        shape = (source.get('source_ref') or {}).get('block_id') or ''
        items.append({
            'element_id': element, 'slide': source['page'], 'reasons': reasons[element],
            'excerpt': parsed['markdown'][source['start']:source['end']],
            'has_image': source['kind'] == 'image' and bool(_SHAPE.fullmatch(shape)),
            'shape': shape,
        })
    if require_complete:
        kinds = {reason.partition(':')[0].lower() for reason in parsed['review_reasons']}
        described = {kind for values in reasons.values() for kind in values}
        if not items or kinds != described or {row['element_id'] for row in items} != set(reasons):
            raise HTTPException(409)
    return items


def _xml(package, member):
    if package.getinfo(member).file_size > 4 * 1024**2:
        raise ValueError('pptx_xml_too_large')
    content = package.read(member)
    # OPC slide parts do not require a DTD.
    if b'\x00' in content or b'<!DOCTYPE' in content.upper():
        raise ValueError('unsupported_pptx_xml')
    return ElementTree.fromstring(content)


def _related_part(package, part, relation_id):
    directory, filename = posixpath.split(part)
    relationships = _xml(package, posixpath.join(directory, '_rels', filename + '.rels'))
    target = next(item for item in relationships if item.get('Id') == relation_id)
    if target.get('TargetMode') == 'External':
        raise ValueError('external_pptx_relationship')
    path = target.attrib['Target']
    return posixpath.normpath(path.lstrip('/') if path.startswith('/') else posixpath.join(directory, path))


def read_review_image(original_key, content_hash, shape):
    match = _SHAPE.fullmatch(shape)
    if match is None:
        raise HTTPException(404)
    number, shape_id = match.groups()
    data = _checked_object(original_key, content_hash)
    try:
        with ZipFile(BytesIO(data)) as package:
            main = 'ppt/presentation.xml'
            slide_id = _xml(package, main).findall('p:sldIdLst/p:sldId', _NS)[int(number) - 1]
            slide = _related_part(package, main, slide_id.attrib[f"{{{_NS['r']}}}id"])
            if not slide.startswith('ppt/slides/'):
                raise ValueError('invalid_pptx_slide')
            picture = next(pic for pic in _xml(package, slide).findall('.//p:pic', _NS)
                           if pic.find('p:nvPicPr/p:cNvPr', _NS).get('id') == shape_id)
            blip = picture.find('p:blipFill/a:blip', _NS)
            media = _related_part(package, slide, blip.attrib[f"{{{_NS['r']}}}embed"])
            if not media.startswith('ppt/media/') or package.getinfo(media).file_size > 16 * 1024**2:
                raise ValueError('unsupported_pptx_media')
            mime, signature = _PICTURES[posixpath.splitext(media)[1].lower()]
            image = package.read(media)
            if not image.startswith(signature):
                raise ValueError('invalid_picture')
            return image, mime
    except (AttributeError, BadZipFile, ElementTree.ParseError, IndexError, KeyError,
            RuntimeError, StopIteration, ValueError) as exc:
        raise HTTPException(404) from exc
