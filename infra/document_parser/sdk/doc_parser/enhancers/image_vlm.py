from __future__ import annotations

import json
import os
import base64
import mimetypes
import urllib.request
from pathlib import Path
from typing import Any

from doc_parser.adapters.base import ParseOptions, PrecheckResult, RawDocument
from doc_parser.schema.document import ImageElement


class ImageVlmEnhancer:
    name = "image_vlm"

    def enabled(self, precheck: PrecheckResult, options: ParseOptions) -> bool:
        return options.enable_image_vlm

    def apply(self, doc: RawDocument, ctx: dict[str, Any] | None = None) -> RawDocument:
        options = (ctx or {}).get("options")
        endpoint = None
        max_calls = 50
        if isinstance(options, ParseOptions):
            endpoint = options.vlm_endpoint or os.environ.get("DOC_PARSER_VLM_ENDPOINT")
            max_calls = options.vlm_max_calls
        else:
            endpoint = os.environ.get("DOC_PARSER_VLM_ENDPOINT")
        if not endpoint:
            doc.extra.setdefault("enhancer_warnings", []).append("image_vlm_no_endpoint")
            return doc
        calls = 0
        for el in doc.elements:
            if calls >= max_calls:
                doc.extra.setdefault("enhancer_warnings", []).append("image_vlm_max_calls")
                break
            if not isinstance(el, ImageElement) or el.image.is_decorative or el.image.vlm_description:
                continue
            if not el.image.ref:
                continue
            calls += 1
            try:
                el.image.vlm_description = _describe(endpoint, el.image.ref, el.image.caption,
                    timeout=options.vlm_timeout_s if isinstance(options, ParseOptions) else 30,
                    max_mb=options.vlm_max_image_mb if isinstance(options, ParseOptions) else 10)
            except Exception as exc:
                doc.extra.setdefault("enhancer_warnings", []).append(f"image_vlm_failed:{el.id}:{type(exc).__name__}")
        return doc


def _describe(endpoint: str, ref: str, caption: str | None, *, timeout=30, max_mb=10) -> str:
    path = Path(ref)
    if path.stat().st_size > max_mb * 1024 * 1024:
        raise ValueError('VLM image exceeds configured size')
    mime = mimetypes.guess_type(path.name)[0] or 'application/octet-stream'
    image = 'data:' + mime + ';base64,' + base64.b64encode(path.read_bytes()).decode('ascii')
    payload = json.dumps({"image": image, "prompt": f"Extract visible text and describe relationships in the figure. Do not invent missing values. Caption: {caption or ''}"}).encode()
    req = urllib.request.Request(endpoint, data=payload, headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read(1024 * 1024).decode("utf-8"))
    if isinstance(data, dict):
        text = data.get('description') or data.get('text')
        if isinstance(text, str) and text.strip():
            return text
    raise ValueError('VLM response has no description text')
