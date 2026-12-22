from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from doc_parser.adapters.base import ParseOptions, PrecheckResult, RawDocument
from doc_parser.adapters.mineru_map import map_mineru_payload
from doc_parser.errors import EngineMissing, ParserError
from doc_parser.infra.storage import persist_payload_images, temporary_directory

_VALID_TIERS = {"flash", "basic", "standard", "advanced"}


class PdfMinerUAdapter:
    format = "pdf"
    name = "pdf_mineru"
    _file_type = "pdf"

    def can_handle(self, path: str, precheck: PrecheckResult) -> bool:
        return precheck.file_type == "pdf"

    def quality_hint(self) -> dict[str, Any]:
        return {"implemented": True, "role": "primary", "format": "pdf"}

    def parse(self, path: str, options: ParseOptions) -> RawDocument:
        if not mineru_available():
            raise EngineMissing("mineru")
        page_count = options.page_count_hint
        if page_count is None:
            page_count = _pdf_page_count(path)
        payload = _load_or_run_mineru(path, options.mineru_tier, page_count=page_count,
                                      table_merge_enable=options.continuous_tables)
        raw = map_mineru_payload(payload, parser_version=_mineru_version())
        raw.extra["mineru_tier"] = _effective_tier(options.mineru_tier)
        from doc_parser.adapters.pdf_geometry import unrotate_mineru
        return unrotate_mineru(raw, path)


def mineru_available() -> bool:
    if shutil.which("mineru"):
        return True
    try:
        import mineru  # noqa: F401

        return True
    except ImportError:
        return False


def _effective_tier(tier: str) -> str:
    if tier in _VALID_TIERS:
        return tier
    return "standard"


def _pdf_page_count(path: str) -> int | None:
    try:
        import fitz

        doc = fitz.open(path)
        try:
            return doc.page_count
        finally:
            doc.close()
    except Exception:
        return None


def _mineru_version() -> str:
    try:
        import importlib.metadata

        return importlib.metadata.version("mineru")
    except Exception:
        return "mineru"


def _load_or_run_mineru(path: str, tier: str, *, page_count: int | None = None,
                        table_merge_enable: bool = True) -> dict[str, Any] | list[Any]:
    fixture = os.environ.get("DOC_PARSER_MINERU_JSON")
    if fixture and Path(fixture).is_file():
        payload = json.loads(Path(fixture).read_text(encoding="utf-8"))
        persist_payload_images(payload, Path(fixture).parent)
        return payload
    if not mineru_available():
        raise EngineMissing("mineru")
    # Prefer in-process Python API (stable on Windows); CLI is secondary.
    try:
        return _run_mineru_python(path, tier, page_count=page_count,
                                  table_merge_enable=table_merge_enable)
    except EngineMissing:
        raise
    except Exception as py_exc:
        try:
            return _run_mineru_cli_to_payload(path, tier, table_merge_enable=table_merge_enable)
        except Exception as cli_exc:
            raise ParserError(
                "ENGINE_FAILED",
                f"MinerU python failed: {py_exc}; cli failed: {cli_exc}",
            ) from cli_exc


def _run_mineru_python(path: str, tier: str, *, page_count: int | None = None,
                       table_merge_enable: bool = True) -> dict[str, Any]:
    try:
        from mineru import parse
    except ImportError as exc:
        raise EngineMissing("mineru") from exc

    use_tier = _effective_tier(tier)
    page_range = ""
    if page_count and page_count > 0:
        page_range = f"1-{page_count}"
    previous_table_merge = os.environ.get('MINERU_TABLE_MERGE_ENABLE')
    os.environ['MINERU_TABLE_MERGE_ENABLE'] = '1' if table_merge_enable else '0'
    try:
        result = parse(path, tier=use_tier, page_range=page_range or "all",
                       ocr_mode='txt' if use_tier == 'flash' else 'auto',
                       image_analysis=use_tier != 'flash')  # type: ignore[arg-type]
    except TypeError:
        # older/newer signatures
        result = parse(path, tier=use_tier)  # type: ignore[arg-type]
    finally:
        if previous_table_merge is None:
            os.environ.pop('MINERU_TABLE_MERGE_ENABLE', None)
        else:
            os.environ['MINERU_TABLE_MERGE_ENABLE'] = previous_table_merge
    # ParseResult.to_dict() intentionally excludes PDF image_base64. Read the
    # lossless middle representation before that serialization boundary.
    middle = getattr(result, 'middle_json', None)
    if callable(getattr(middle, 'to_dict', None)):
        payload = middle.to_dict()
        persist_payload_images(payload, Path(path).resolve().parent)
        return payload
    payload = result.to_dict()
    # Newer APIs omit PDF image bytes from to_dict(); save materializes assets.
    if callable(getattr(result, 'save', None)):
        try:
            from mineru.parser.writer import FileBasedDataWriter
        except ImportError:
            pass
        else:
            with tempfile.TemporaryDirectory(prefix='mineru_assets_', dir=temporary_directory()) as td:
                result.save(FileBasedDataWriter(td))
                exported = Path(td) / 'middle_json.json'
                if exported.is_file():
                    payload = json.loads(exported.read_text(encoding='utf-8'))
                    persist_payload_images(payload, Path(td))
    if not isinstance(payload, dict):
        raise ParserError("ENGINE_FAILED", "MinerU parse returned non-dict payload")
    persist_payload_images(payload, Path(path).resolve().parent)
    return payload


def _run_mineru_cli_to_payload(path: str, tier: str, *, table_merge_enable: bool = True) -> dict[str, Any]:
    exe = shutil.which("mineru")
    if not exe:
        raise EngineMissing("mineru")
    with tempfile.TemporaryDirectory(prefix="mineru_cli_", dir=temporary_directory()) as td:
        outdir = Path(td)
        out_file = outdir / "out.md"
        cmd = [exe, "parse", str(path), "--force", "--json", "-o", str(out_file), "--pages", "all"]
        use_tier = _effective_tier(tier)
        cmd.extend(["--tier", use_tier])
        env = os.environ.copy()
        env['MINERU_TABLE_MERGE_ENABLE'] = '1' if table_merge_enable else '0'
        env.setdefault("PYTHONIOENCODING", "utf-8")
        env.setdefault("PYTHONUTF8", "1")
        proc = subprocess.run(cmd, capture_output=True, timeout=600, env=env)
        stdout = (proc.stdout or b"").decode("utf-8", errors="replace")
        stderr = (proc.stderr or b"").decode("utf-8", errors="replace")
        found = list(outdir.rglob("*.json"))
        for f in found:
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                if isinstance(data, dict) and ("pages" in data or "schema" in data):
                    persist_payload_images(data, f.parent)
                    return data
            except Exception:
                continue
        # Some CLI versions emit JSON on stdout
        try:
            data = json.loads(stdout)
            if isinstance(data, dict):
                persist_payload_images(data, outdir)
                return data
        except Exception:
            pass
        if proc.returncode != 0:
            raise ParserError("ENGINE_FAILED", (stderr or stdout)[-2000:] or "mineru cli failed")
        raise ParserError("ENGINE_FAILED", "MinerU CLI produced no JSON output")
