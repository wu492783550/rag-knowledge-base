"""Parser artifact contract and source coordinates for frozen chunks."""

FORMATS = {".docx", ".pdf", ".pptx", ".xlsx"}
MAX_RESPONSE_BYTES = 64 * 1024 * 1024
SCHEMA_VERSION = "1.5"
RENDERER_VERSION = "structured-markdown-v5"
RUNTIME_ERRORS = {"ENGINE_MISSING", "INVALID_CONFIG", "ISOLATION_FAILED", "TIMEOUT"}


def attach_document_chunk_sources(documents, parsed, lower=0, upper=None):
    """Trust ordered offsets only when the chunks reproduce the whole document."""
    source = parsed["markdown"]
    starts = []
    upper = len(source) if upper is None else upper
    cursor = lower
    for document in documents:
        while cursor < upper and source[cursor].isspace():
            cursor += 1
        if not document.page_content or not source.startswith(document.page_content, cursor, upper):
            break
        starts.append(cursor)
        cursor += len(document.page_content)
    partitioned = len(starts) == len(documents) and not source[cursor:upper].strip()
    for index, document in enumerate(documents):
        chunk = document.page_content
        start = starts[index] if partitioned else source.find(chunk, lower, upper)
        if not partitioned and (not chunk or source.find(chunk, start + 1, upper) >= 0):
            start = -1
        attach_chunk_sources(document, parsed, start)
        children = getattr(document, "children", None)
        if children:
            if start >= 0:
                attach_document_chunk_sources(children, parsed, start, start + len(chunk))
            else:
                for child in children:
                    attach_chunk_sources(child, parsed)


def attach_chunk_sources(document, parsed, start=None):
    source = parsed["markdown"]
    chunk = document.page_content
    if start is None:
        start = source.find(chunk)
        if not chunk or (start >= 0 and source.find(chunk, start + 1) >= 0):
            start = -1

    intervals = []
    exact = start >= 0
    if exact:
        intervals.append((start, start + len(chunk)))
    elif source.find(chunk) < 0:
        # Augmented chunks may contain copied headings or generated text.
        # Keep only verbatim lines with a single occurrence in the source.
        for line in chunk.splitlines():
            if line.strip():
                offset = source.find(line)
                if (offset >= 0 and source.find(line, offset + 1) < 0
                        and (offset == 0 or source[offset - 1] in "\r\n")
                        and (offset + len(line) == len(source) or source[offset + len(line)] in "\r\n")):
                    intervals.append((offset, offset + len(line)))

    spans = []
    complete = exact
    for start, end in intervals:
        clipped = [
            item | {"start": max(start, item["start"]), "end": min(end, item["end"])}
            for item in parsed["sources"]
            if item["start"] < end and start < item["end"]
        ]
        spans.extend(clipped)
        cursor = start
        for item in sorted(clipped, key=lambda span: span["start"]):
            if source[cursor:item["start"]].strip():
                complete = False
            cursor = max(cursor, item["end"])
        if source[cursor:end].strip():
            complete = False
    pages = {item["page"] for item in spans if item.get("page") is not None}
    document.metadata.pop("page", None)
    if complete and len(pages) == 1 and all(item.get("page") in pages and not item.get("page_span") for item in spans):
        document.metadata["page"] = next(iter(pages))
    document.metadata["rag_source_v1"] = {
        "format_version": parsed["renderer_version"],
        "coordinate_system": "parser_markdown_unicode",
        "source_sha256": parsed["source_sha256"],
        "status": "complete" if complete and spans else "partial",
        "spans": spans,
    }
