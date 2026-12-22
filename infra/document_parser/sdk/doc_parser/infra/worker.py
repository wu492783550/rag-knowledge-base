"""Dedicated interpreter entry point; never imports the host application's __main__."""
import importlib
import json
import sys
from pathlib import Path


def main():
    request_path, result_path = map(Path, sys.argv[1:3])
    # Parent assigns the OS lifetime boundary before allowing engine code to run.
    if sys.stdin.readline().strip() != 'go':
        return
    try:
        request = json.loads(request_path.read_text(encoding='utf-8'))
        fn = getattr(importlib.import_module(request['module']), request['function'])
        result = {'ok': True, 'data': fn(request['payload'])}
        encoded = json.dumps(result, ensure_ascii=False).encode('utf-8')
    except Exception as exc:
        from doc_parser.errors import ParserError
        result = {'ok': False, 'code': exc.code if isinstance(exc, ParserError) else 'ENGINE_FAILED',
                  'message': exc.message if isinstance(exc, ParserError) else str(exc),
                  'engine': getattr(exc, 'engine', None)}
        encoded = json.dumps(result, ensure_ascii=False).encode('utf-8')
    result_path.write_bytes(encoded)


if __name__ == '__main__':
    main()
