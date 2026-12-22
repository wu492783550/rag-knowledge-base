"""HTTP entry point for document parsing skills. Run with --app-dir infra/document_parser."""
import asyncio
import hmac
import os
import sys
import tempfile
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Request, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).resolve().parent / 'sdk'))
from doc_parser.errors import ParserError
from doc_parser.infra.config import load_config
from doc_parser.infra.isolated import run_isolated
from doc_parser.infra.storage import temporary_directory

Format = Literal['pdf', 'docx', 'xlsx', 'pptx', 'txt', 'md', 'markdown']
bearer = HTTPBearer(auto_error=False)


class QualityReport(BaseModel):
    policy: str
    total_units: int
    affected_units: int
    affected_locations: list[str]
    masked_month_locations: list[str]
    unresolved_reasons: list[str]
    accepted: bool


class ParseArtifact(BaseModel):
    schema_version: str
    renderer_version: str
    source_sha256: str
    markdown: str
    sources: list[dict]
    ready_for_indexing: bool
    publication_quality: QualityReport
    review_reasons: list[str] = Field(default_factory=list)


def parse_request(payload):
    from doc_parser.adapters.base import ParseOptions
    from doc_parser.exporters.markdown import RENDERER_VERSION
    from doc_parser.plugin import create_plugin
    from doc_parser.schema.version import SCHEMA_VERSION
    from parse_upload import parse_artifact
    from text_adapter import parse_text

    source = Path(payload['source'])
    os.environ['DOC_PARSER_DATA_DIR'] = str(source.parent / 'runtime')
    data = source.read_bytes()
    if source.suffix in {'.txt', '.md', '.markdown'}:
        return parse_text(data, schema_version=SCHEMA_VERSION, renderer_version=RENDERER_VERSION,
                          localized_quality=True)
    pdf = source.suffix == '.pdf'
    options = ParseOptions(continuous_tables=pdf, prefer_light_pdf=pdf, scan_pdf=pdf,
                           rotate_empty_scan=pdf, scan_tables=pdf, verify_table_cells=pdf,
                           normalize_pptx_ocr=source.suffix == '.pptx',
                           preserve_docx_unmarked_rows=source.suffix == '.docx', verify_office_content=not pdf)
    plugin = create_plugin(config=payload['config'], use_cache=False)
    result, quality = parse_artifact(plugin, data, source.name, options, localized_quality=True)
    artifact = result.model_dump(mode='json', include={
        'schema_version', 'renderer_version', 'source_sha256', 'markdown', 'sources', 'ready_for_indexing',
        'review_reasons',
    })
    return artifact | {'publication_quality': quality}


def create_app():
    token = os.environ['DOCUMENT_PARSER_TOKEN'].encode()
    if not token:
        raise ValueError('Set DOCUMENT_PARSER_TOKEN before starting the service')
    config_path = os.environ.get('DOCUMENT_PARSER_CONFIG')
    config = load_config(config_path)
    limit = config.max_size_mb * 1024 * 1024
    slot = asyncio.Lock()
    app = FastAPI(title='Document Parser Skill API', version='1.0')

    def authenticate(credentials: Annotated[HTTPAuthorizationCredentials | None, Security(bearer)]):
        if credentials is None or not hmac.compare_digest(credentials.credentials.encode(), token):
            raise HTTPException(401, 'unauthorized', headers={'WWW-Authenticate': 'Bearer'})

    @app.post('/v1/parse/{format}', dependencies=[Depends(authenticate)], operation_id='parseDocument',
              openapi_extra={'requestBody': {'required': True, 'content': {'application/octet-stream': {
                  'schema': {'type': 'string', 'format': 'binary'}}}}})
    async def parse(format: Format, request: Request) -> ParseArtifact:
        if request.headers.get('content-type', '').partition(';')[0].lower() != 'application/octet-stream':
            raise HTTPException(415, 'expected_binary_file')
        if slot.locked():
            raise HTTPException(429, 'parser_busy', headers={'Retry-After': '2'})
        async with slot:
            with tempfile.TemporaryDirectory(dir=temporary_directory()) as directory:
                source = Path(directory) / ('upload.' + format)
                size = 0
                with source.open('wb') as file:
                    async for chunk in request.stream():
                        size += len(chunk)
                        if size > limit:
                            raise HTTPException(413, 'document_too_large')
                        file.write(chunk)
                if not size:
                    raise HTTPException(422, 'empty_document')
                try:
                    return await asyncio.to_thread(
                        run_isolated, __name__, 'parse_request', {'source': str(source), 'config': config_path},
                        timeout_s=config.runtime.timeout_s, memory_mb=config.runtime.memory_mb,
                        result_max_mb=config.runtime.result_max_mb)
                except ParserError as exc:
                    status = {'TIMEOUT': 504, 'ENGINE_MISSING': 503, 'ISOLATION_FAILED': 503,
                              'RESULT_TOO_LARGE': 413, 'MEMORY_LIMIT': 413}.get(exc.code, 422)
                    raise HTTPException(status, exc.code) from exc

    return app
