from __future__ import annotations

import argparse
import json
import sys

from doc_parser.adapters.base import ParseOptions
from doc_parser.errors import ParserError
from doc_parser.feedback.eval_set import EvalSet
from doc_parser.feedback.failure_queue import FailureQueue
from doc_parser.feedback.review import apply_ops
from doc_parser.infra.config import load_config
from doc_parser.orchestrator.pipeline import parse_file
from doc_parser.precheck.detector import precheck
from doc_parser.schema.document import Document
from doc_parser.schema.version import SCHEMA_VERSION


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="doc-parser")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_ver = sub.add_parser("version", help="print schema version")
    p_ver.set_defaults(func=_cmd_version)

    p_pre = sub.add_parser("precheck", help="run format precheck")
    p_pre.add_argument("path")
    p_pre.set_defaults(func=_cmd_precheck)

    p_parse = sub.add_parser("parse", help="parse a file to AST JSON")
    p_parse.add_argument("path")
    p_parse.add_argument("-o", "--output")
    p_parse.add_argument("--tier", default="auto")
    p_parse.add_argument("--config")
    p_parse.add_argument("--no-cache", action="store_true")
    p_parse.add_argument("--latency-sensitive", action="store_true",
                         help="Prefer a page-covered Basic preview for complex searchable PDFs on auto")
    p_parse.add_argument("--enable-vlm", action="store_true")
    p_parse.add_argument("--format", choices=["ast", "markdown", "chunking-json"], default="ast")
    p_parse.add_argument('--allow-review', action='store_true', help='Export review-only chunking JSON with readiness and reasons')
    p_parse.add_argument('--ocr-backend', choices=['auto', 'windows', 'paddle'], default='auto')
    p_parse.set_defaults(func=_cmd_parse)

    p_fail = sub.add_parser("failures", help="list open failure-queue items")
    p_fail.set_defaults(func=_cmd_failures)

    p_rev = sub.add_parser("review-apply", help="apply review ops JSON to an AST file")
    p_rev.add_argument("ast")
    p_rev.add_argument("ops")
    p_rev.add_argument("-o", "--output", required=True)
    p_rev.add_argument("--to-eval", action="store_true", help="also write gold into eval set")
    p_rev.set_defaults(func=_cmd_review)

    p_eval = sub.add_parser("eval", help="evaluate prediction AST against eval-set gold")
    p_eval.add_argument("ast")
    p_eval.set_defaults(func=_cmd_eval)

    p_serve = sub.add_parser("serve", help="run HTTP API (requires fastapi/uvicorn)")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8080)
    p_serve.set_defaults(func=_cmd_serve)

    args = parser.parse_args(argv)
    if args.cmd == 'parse' and args.allow_review and args.format != 'chunking-json':
        parser.error('--allow-review requires --format chunking-json to preserve readiness metadata')
    return args.func(args)


def _cmd_version(_args: argparse.Namespace) -> int:
    print(SCHEMA_VERSION)
    return 0


def _cmd_precheck(args: argparse.Namespace) -> int:
    result = precheck(args.path)
    print(result.model_dump_json(indent=2))
    return 0 if result.file_type != "unknown" else 2


def _cmd_parse(args: argparse.Namespace) -> int:
    options = ParseOptions(mineru_tier=args.tier, latency_sensitive=args.latency_sensitive,
                           enable_image_vlm=args.enable_vlm, ocr_backend=args.ocr_backend)
    config = load_config(args.config) if args.config else None
    try:
        doc = parse_file(args.path, options=options, config=config, use_cache=not args.no_cache)
    except ParserError as exc:
        print(f"{exc.code}: {exc.message}", file=sys.stderr)
        return 3
    try:
        if args.format == "ast":
            payload = doc.model_dump_json(indent=2, by_alias=True)
        else:
            from doc_parser.exporters import to_chunking_document
            result = to_chunking_document(doc, allow_review=args.allow_review)
            payload = result.markdown if args.format == "markdown" else result.model_dump_json(indent=2)
    except ParserError as exc:
        print(f"{exc.code}: {exc.message}", file=sys.stderr)
        return 4
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(payload)
    else:
        print(payload)
    if doc.errors and any(e.severity == "error" for e in doc.errors) and not doc.elements:
        return 4
    return 0


def _cmd_failures(_args: argparse.Namespace) -> int:
    print(json.dumps(FailureQueue().list_open(), ensure_ascii=False, indent=2))
    return 0


def _cmd_review(args: argparse.Namespace) -> int:
    doc = Document.model_validate_json(open(args.ast, encoding="utf-8").read())
    ops = json.loads(open(args.ops, encoding="utf-8").read())
    if isinstance(ops, dict):
        ops = ops.get("ops") or []
    if args.to_eval:
        doc = EvalSet().from_review(doc, ops, tags=[doc.source.file_type])
    else:
        doc = apply_ops(doc, ops)
    open(args.output, "w", encoding="utf-8").write(doc.model_dump_json(indent=2, by_alias=True))
    return 0


def _cmd_eval(args: argparse.Namespace) -> int:
    doc = Document.model_validate_json(open(args.ast, encoding="utf-8").read())
    print(json.dumps(EvalSet().evaluate_prediction(doc), ensure_ascii=False, indent=2))
    return 0


def _cmd_serve(args: argparse.Namespace) -> int:
    try:
        import uvicorn
        from doc_parser.api.app import create_app
    except ImportError:
        print("install fastapi uvicorn python-multipart first", file=sys.stderr)
        return 3
    uvicorn.run(create_app(), host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
