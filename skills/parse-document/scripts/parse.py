"""Upload one attachment to the configured parser and save its UTF-8 JSON artifact."""
import argparse
import hashlib
import http.client
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('file', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    url = urlsplit(os.environ.get('DOCUMENT_PARSER_URL', ''))
    token = os.environ.get('DOCUMENT_PARSER_TOKEN')
    if not url.hostname or url.username or url.password or url.query or url.fragment or not token:
        parser.error('Configure DOCUMENT_PARSER_URL and DOCUMENT_PARSER_TOKEN')
    if url.scheme == 'https':
        connection = http.client.HTTPSConnection
    elif url.scheme == 'http' and url.hostname in {'localhost', '127.0.0.1', '::1'}:
        connection = http.client.HTTPConnection
    else:
        parser.error('Use HTTPS or a loopback HTTP service')
    suffix = args.file.suffix.lower().lstrip('.')
    if suffix not in {'pdf', 'docx', 'xlsx', 'pptx', 'txt', 'md', 'markdown'}:
        parser.error('Unsupported file extension')
    if args.output and args.output.exists():
        parser.error('Output already exists')
    client = connection(url.hostname, url.port, timeout=360)
    try:
        with args.file.open('rb') as file:
            digest = hashlib.file_digest(file, 'sha256').hexdigest()
            file.seek(0)
            client.request('POST', f'{url.path.rstrip("/")}/v1/parse/{suffix}', body=file, headers={
                'Content-Type': 'application/octet-stream', 'Content-Length': str(os.fstat(file.fileno()).st_size),
                'Authorization': 'Bearer ' + token})
            response = client.getresponse()
            if response.status != 200:
                raise SystemExit(f'HTTP {response.status}: {response.read(512).decode("utf-8", "replace")}')
            body = response.read()
        result = json.loads(body)
        if result['source_sha256'] != digest:
            raise ValueError('Attachment hash differs from returned artifact')
        if args.output:
            with args.output.open('xb') as target:
                target.write(body)
        else:
            sys.stdout.buffer.write(body)
    finally:
        client.close()


if __name__ == '__main__':
    main()
