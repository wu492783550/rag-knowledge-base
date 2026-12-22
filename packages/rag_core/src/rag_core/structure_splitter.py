"""Versioned structural splitting rules.

Budgets count Unicode characters. The caller supplies the fallback for long prose.
"""

import os
import re
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, field

STRATEGY = "structure-v1"
_FENCE = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")
_HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+\S")
_CHAPTER = re.compile(r"^第[零〇一二三四五六七八九十百千0-9]+(章|节|篇|部分)\s*\S.*$")
_TABLE_RULE = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?\s*$")
_LIST = re.compile(r"^\s*(?:[-*+]\s+|\d+(?:[.)](?:\s+|$)|、\s*)|[一二三四五六七八九十]+、)")


def prepare_new_rule(process_rule: dict | None, doc_form: str = "text_model") -> dict | None:
    """Freeze the new default at request boundaries, never while loading saved rules."""
    result = deepcopy(process_rule)
    if result:
        for name in ('segmentation', 'subchunk_segmentation'):
            section = (result.get('rules') or {}).get(name)
            if isinstance(section, dict) and section.get('strategy') in {STRATEGY, 'structure-v2', 'structure-v3', 'structure-v4'}:
                if result.get('mode') != 'custom' or doc_form != 'text_model' or name != 'segmentation':
                    raise ValueError('structure_strategy_requires_text_model')
    if result and result.get("mode") == "custom":
        segmentation = (result.get("rules") or {}).get("segmentation")
        if isinstance(segmentation, dict):
            if doc_form == "text_model":
                default = os.environ.get("RAG_DEFAULT_CHUNK_STRATEGY", STRATEGY)
                if default not in {"legacy", STRATEGY, 'structure-v2', 'structure-v3', 'structure-v4'}:
                    raise ValueError("unsupported_default_chunking_strategy")
                segmentation.setdefault("strategy", default)
            elif segmentation.get("strategy") in {STRATEGY, 'structure-v2', 'structure-v3', 'structure-v4'}:
                raise ValueError("structure_strategy_requires_text_model")
    return result


def clean_preserving_structure(text: str, process_rule: dict, native_clean: Callable) -> str:
    """Keep code and leading indentation when normalizing redundant prose spaces."""
    rule = deepcopy(process_rule)
    normalize = False
    for item in (rule.get("rules") or {}).get("pre_processing_rules") or []:
        if item.get("id") == "remove_extra_spaces" and item.get("enabled"):
            normalize = True
            item["enabled"] = False
    text = native_clean(text, rule)
    if not normalize:
        return text
    output = []
    fence = ""
    blank_lines = 0
    for line in text.splitlines(keepends=True):
        marker = _FENCE.match(line.rstrip("\r\n"))
        if marker:
            if not fence:
                fence = marker[1]
            elif marker[1][0] == fence[0] and len(marker[1]) >= len(fence) and not marker[2].strip():
                fence = ""
            output.append(line)
            blank_lines = 0
            continue
        if fence:
            output.append(line)
            continue
        if not line.strip():
            blank_lines += 1
            if blank_lines <= 1:
                output.append(line)
            continue
        blank_lines = 0
        if "|" in line:
            output.append(line)
        else:
            indent = re.match(r"^[ \t]*", line)[0]
            output.append(indent + re.sub(r"[ \t]{2,}", " ", line[len(indent):]))
    return "".join(output)


@dataclass(frozen=True)
class _Unit:
    text: str
    kind: str = "prose"
    intro: str = ""


def _heading_level(line: str) -> int | None:
    if match := _HEADING.match(line):
        return len(match[1])
    if match := _CHAPTER.match(line.strip()):
        return 2 if match[1] == "节" else 1
    return None


def _sections(text: str):
    headings: list[tuple[int, str]] = []
    body: list[str] = []
    fence = ""
    for line in text.splitlines():
        marker = _FENCE.match(line)
        if marker:
            if not fence:
                fence = marker[1]
            elif marker[1][0] == fence[0] and len(marker[1]) >= len(fence) and not marker[2].strip():
                fence = ""
            body.append(line)
            continue
        level = None if fence else _heading_level(line)
        if level is not None:
            if any(part.strip() for part in body):
                yield "\n".join(title for _, title in headings), "\n".join(body)
            elif headings and level <= headings[-1][0]:
                yield "", "\n".join(title for _, title in headings)
            body = []
            while headings and headings[-1][0] >= level:
                headings.pop()
            headings.append((level, line.strip()))
        else:
            body.append(line)
    if any(part.strip() for part in body):
        yield "\n".join(title for _, title in headings), "\n".join(body)
    elif headings:
        yield "", "\n".join(title for _, title in headings)


def _units(body: str, separator: str) -> list[_Unit]:
    lines = body.splitlines()
    result: list[_Unit] = []
    prose: list[str] = []

    def flush():
        value = "\n".join(prose).strip()
        if value:
            parts = value.split(separator) if separator else [value]
            result.extend(_Unit(part.strip()) for part in parts if part.strip())
        prose.clear()

    index = 0
    while index < len(lines):
        line = lines[index]
        if not line.strip():
            flush()
            index += 1
        elif fence := _FENCE.match(line):
            flush()
            block = [line]
            index += 1
            while index < len(lines):
                block.append(lines[index])
                closing = _FENCE.match(lines[index])
                index += 1
                if (closing and closing[1][0] == fence[1][0]
                        and len(closing[1]) >= len(fence[1]) and not closing[2].strip()):
                    break
            result.append(_Unit("\n".join(block), "code"))
        elif index + 1 < len(lines) and "|" in line and _TABLE_RULE.match(lines[index + 1]):
            flush()
            block = [line, lines[index + 1]]
            index += 2
            while index < len(lines) and lines[index].strip() and "|" in lines[index]:
                block.append(lines[index])
                index += 1
            result.append(_Unit("\n".join(block), "table"))
        elif _LIST.match(line):
            flush()
            intro = ""
            if result and result[-1].kind == "prose" and result[-1].text.endswith((":", "：")):
                intro = result.pop().text
            block = []
            root_indent = len(line) - len(line.lstrip())
            while index < len(lines):
                if not lines[index].strip():
                    following = index
                    while following < len(lines) and not lines[following].strip():
                        following += 1
                    if (following < len(lines)
                            and (len(lines[following]) - len(lines[following].lstrip()) > root_indent
                                 or (len(lines[following]) - len(lines[following].lstrip()) == root_indent
                                     and _LIST.match(lines[following])))):
                        block.extend(lines[index:following])
                        index = following
                    else:
                        break
                if not _LIST.match(lines[index]) and not lines[index].startswith((" ", "\t")):
                    break
                block.append(lines[index])
                index += 1
            result.append(_Unit("\n".join(block), "list", intro))
        else:
            prose.append(line)
            index += 1
    flush()
    return result


def _pack_records(records: list[str], prefix: str, suffix: str, budget: int) -> list[str]:
    if not records or len(prefix + suffix) > budget:
        raise ValueError("structured_unit_too_large")
    parts = []
    current: list[str] = []
    for record in records:
        if len(prefix + record + suffix) > budget:
            raise ValueError("structured_unit_too_large")
        if current and len(prefix + "\n".join([*current, record]) + suffix) > budget:
            parts.append(prefix + "\n".join(current) + suffix)
            current = []
        current.append(record)
    if current:
        parts.append(prefix + "\n".join(current) + suffix)
    return parts


@dataclass
class _ListItem:
    indent: int
    parts: list = field(default_factory=list)


def _continue_list(unit: _Unit, budget: int, split_long, continuation_parts) -> list[str]:
    roots: list[_ListItem] = []
    stack: list[_ListItem] = []
    for line in unit.text.splitlines():
        indent = len(line) - len(line.lstrip())
        if _LIST.match(line):
            while stack and indent <= stack[-1].indent:
                stack.pop()
            item = _ListItem(indent, [line])
            (stack[-1].parts if stack else roots).append(item)
            stack.append(item)
        else:
            while len(stack) > 1 and line.strip() and indent < stack[-1].indent:
                stack.pop()
            stack[-1].parts.append(line)

    def render(item):
        return '\n'.join(render(part) if isinstance(part, _ListItem) else part for part in item.parts)

    def fragment(text, size):
        if size <= 0:
            raise ValueError('structured_unit_too_large')
        if not text.strip():
            return []
        if len(text) <= size:
            return [text]
        if split_long is None:
            raise ValueError('native_splitter_required')
        pieces = split_long(text, size, 0)
        if not pieces or any(not piece.strip() or len(piece) > size for piece in pieces):
            raise ValueError('native_splitter_budget_exceeded')
        return pieces

    def expand(item, size):
        text = render(item)
        if len(text) <= size:
            return [text]
        child_index = next((i for i, part in enumerate(item.parts) if isinstance(part, _ListItem)), None)
        if child_index is not None:
            # Every applicable parent condition is repeated; it may not be dropped to fit.
            prefix = '\n'.join(item.parts[:child_index]) + '\n'
            if len(prefix) >= size:
                raise ValueError('structured_unit_too_large')
            records = []
            for part in item.parts[child_index:]:
                records.extend(expand(part, size - len(prefix)) if isinstance(part, _ListItem)
                               else fragment(part, size - len(prefix)))
            pieces = _pack_records(records, prefix, '', size)
        else:
            first, *rest = item.parts
            marker = _LIST.match(first)[0]
            if rest and len(first) + 1 < size:
                prefix, body = first + '\n', '\n'.join(rest)
            else:
                prefix, body = marker, '\n'.join([first[len(marker):], *rest])
            pieces = [prefix + part for part in fragment(body, size - len(prefix))]
        if continuation_parts is not None:
            continuation_parts.update(pieces)
        return pieces

    prefix = unit.intro + '\n' if unit.intro else ''
    if len(prefix) >= budget:
        raise ValueError('structured_unit_too_large')
    records = [part for item in roots for part in expand(item, budget - len(prefix))]
    return _pack_records(records, prefix, '', budget)


def _expand(unit: _Unit, budget: int, overlap: int, split_long, *, list_continuation=False, continuation_parts=None) -> list[str]:
    value = (unit.intro + "\n" if unit.intro else "") + unit.text
    if len(value) <= budget:
        return [value]
    lines = unit.text.splitlines()
    if unit.kind == "table":
        return _pack_records(lines[2:], "\n".join(lines[:2]) + "\n", "", budget)
    if unit.kind == "code":
        opening, closing = _FENCE.match(lines[0]), _FENCE.match(lines[-1])
        if not opening or not closing or opening[1][0] != closing[1][0]:
            raise ValueError("unclosed_code_fence")
        return _pack_records(lines[1:-1], lines[0] + "\n", "\n" + lines[-1], budget)
    if unit.kind == "list":
        if list_continuation:
            return _continue_list(unit, budget, split_long, continuation_parts)
        items: list[str] = []
        base_indent = min(len(line) - len(line.lstrip()) for line in lines if _LIST.match(line))
        for line in lines:
            indentation = len(line) - len(line.lstrip())
            if (_LIST.match(line) and indentation == base_indent) or not items:
                items.append(line)
            else:
                items[-1] += "\n" + line
        return _pack_records(items, unit.intro + "\n" if unit.intro else "", "", budget)
    if split_long is None:
        raise ValueError("native_splitter_required")
    parts = split_long(value, budget, min(overlap, budget - 1))
    if not parts or any(len(part) > budget for part in parts):
        raise ValueError("native_splitter_budget_exceeded")
    return parts


def split_structured(
    text: str,
    *,
    max_chars: int,
    overlap: int = 0,
    separator: str = "\n\n",
    split_long: Callable[[str, int, int], list[str]] | None = None,
    list_continuation: bool = False,
    continuation_parts: set[str] | None = None,
    isolate_headings: bool = True,
) -> list[str]:
    """Merge short units within a heading scope, preserving recognized structures.

    A configured separator is a soft boundary in this explicitly versioned strategy.
    Oversized rows/items/lines fail explicitly instead of silently truncating evidence.
    """
    if max_chars <= 0 or not 0 <= overlap < max_chars:
        raise ValueError("invalid_chunk_budget")
    text = text.lstrip("\ufeff")
    if not text.strip():
        return []
    chunks = []
    sections = _sections(text) if isolate_headings else [("", text)]
    for heading, body in sections:
        prefix = heading + "\n\n" if heading else ""
        budget = max_chars - len(prefix)
        if budget <= 0:
            raise ValueError("heading_context_too_large")
        units = [part for unit in _units(body, separator)
                 for part in _expand(unit, budget, overlap, split_long,
                                     list_continuation=list_continuation, continuation_parts=continuation_parts)]
        current: list[str] = []
        for part in units:
            if current and len("\n\n".join([*current, part])) > budget:
                chunks.append(prefix + "\n\n".join(current))
                tail: list[str] = []
                for previous in reversed(current):
                    candidate = [previous, *tail]
                    if len("\n\n".join(candidate)) > overlap:
                        break
                    tail = candidate
                while tail and len("\n\n".join([*tail, part])) > budget:
                    tail.pop(0)
                current = tail
            current.append(part)
        if current:
            chunks.append(prefix + "\n\n".join(current))
    return chunks
