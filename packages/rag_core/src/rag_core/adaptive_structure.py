"""Version four topic detection; storage/model independent, with injected v3 primitives.

Character budgets are hard limits, not a claim about semantic accuracy. Recognition
is deliberately line anchored. Ambiguous Chinese enumerations remain lists unless
a short title is followed by paragraph text or a numbered clause.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass

_NUM = '零〇一二三四五六七八九十百千两0-9'
_MD = re.compile(r'^\s{0,3}(#{1,6})\s+\S')
_CHAPTER = re.compile(r'^第[' + _NUM + r']+(章|节|篇|部分)(?:\s*\S.*)?$')
_ARTICLE = re.compile(r'^第[' + _NUM + r']+条')
_ENUM = re.compile(r'^[' + _NUM + r']+、\s*\S')
_CLAUSE = re.compile(r'^(?:（[' + _NUM + r']+）|\([零〇一二三四五六七八九十百千两]+\)|\([0-9]+\)(?=\s|$))\s*')
_FENCE = re.compile(r'^\s*(`{3,}|~{3,})(.*)$')
_RULE = re.compile(r'^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?\s*$')
_LIST = re.compile(r'^\s*(?:[-*+]\s+|\d+[.)、]\s*|[' + _NUM + r']+、)')


@dataclass
class AdaptiveSplitResult:
    chunks: list[str]
    warnings: list[str]
    stats: dict[str, int]


@dataclass
class _Topic:
    headings: tuple[tuple[int, int, str], ...]
    condition: str
    caption: str
    body: str


@dataclass
class _Condition:
    indent: int
    text: str
    # A standalone introduction governs siblings at its own indentation; a
    # numbered parent governs descendants and expires at a sibling clause.
    inclusive: bool = False


def _indent(line: str) -> int:
    return len(line[:len(line) - len(line.lstrip(' \t\u3000'))].expandtabs(4))


def _candidate(line: str) -> str:
    """Normalize bounded paragraph indentation for recognition only.

    DOCX paragraph offsets are not nesting by themselves. Keep the original line
    for delegation; tabs and spaces here never rewrite code or list contents.
    """
    stripped = line.lstrip(' \t\u3000')
    indent = line[:len(line) - len(stripped)]
    return stripped if len(indent.expandtabs(4)) <= 8 else line


def _protected(lines: list[str]) -> set[int]:
    protected = set()
    fence = ''
    table = False
    for i, line in enumerate(lines):
        marker = _FENCE.match(line)
        if marker:
            protected.add(i)
            if not fence:
                fence = marker[1]
            elif marker[1][0] == fence[0] and len(marker[1]) >= len(fence) and not marker[2].strip():
                fence = ''
            continue
        if fence:
            protected.add(i)
            continue
        if i + 1 < len(lines) and '|' in line and _RULE.match(lines[i + 1]):
            table = True
        if table:
            if line.strip() and '|' in line:
                protected.add(i)
            else:
                table = False
    # Nested list children belong to their actual parent, including Chinese
    # labels which resemble chapters/clauses after paragraph-indent handling.
    # A short Chinese chapter without a colon is not itself a list parent.
    parents = []
    for i, line in enumerate(lines):
        if i in protected or not line.strip():
            continue
        stripped = line.lstrip(' \t\u3000')
        indent = len(line[:len(line) - len(stripped)].expandtabs(4))
        while parents and indent <= parents[-1]:
            parents.pop()
        if parents:
            protected.add(i)
        if _LIST.match(stripped) and (not _ENUM.match(stripped) or stripped.endswith((':', '：'))):
            parents.append(indent)
    return protected


def _boundaries(lines: list[str], protected: set[int]) -> dict[int, int]:
    result = {}
    for i, line in enumerate(lines):
        if i in protected:
            continue
        candidate = _candidate(line)
        title = candidate.strip()
        if match := _MD.match(line):
            result[i] = len(match[1])
        elif match := _CHAPTER.match(title):
            result[i] = 2 if match[1] == '节' else 1
        elif (_ENUM.match(candidate) and len(title) <= 64
              and not re.search(r'[。！？；：:;!?]', title)):
            following = next((j for j in range(i + 1, len(lines)) if lines[j].strip()), None)
            if following is None or following in protected:
                continue
            next_line = _candidate(lines[following])
            # A numbered list with children is not automatically a chapter.
            if (_CLAUSE.match(next_line) or
                    (not next_line.startswith((' ', '\t')) and
                     not _LIST.match(next_line) and not _MD.match(next_line)
                     and not _CHAPTER.match(next_line.strip()))):
                result[i] = 1
    return result


def _caption(line: str, cap: int) -> tuple[str, str]:
    marker = _CLAUSE.match(line)
    assert marker is not None
    end = re.search(r'[。:：]', line[marker.end():])
    if end and marker.end() + end.end() <= cap:
        index = marker.end() + end.end()
    elif len(line) <= cap:
        index = len(line)
    else:
        # A bounded descriptive excerpt is more useful than repeating only the
        # number. The remainder remains source body, so no characters are lost.
        index = max(marker.end(), cap)
    return line[:index].strip(), line[index:].strip()


def split_adaptive(
    text: str, *, max_chars: int, overlap: int = 0, separator: str = '\n\n',
    split_long: Callable, split_structured: Callable, isolate_articles: bool = False,
) -> AdaptiveSplitResult:
    """Isolate chapters/clauses, delegating structured units to the frozen v3.

    Repeat bounded titles and full explicit conditions ending in a colon.
    Arbitrary preambles are emitted once. A necessary condition that cannot fit
    with its heading, caption and body raises rather than being omitted. Overlap never crosses
    topic boundaries. Table rows and code lines retain v3's explicit failures.
    """
    if (type(max_chars) is not int or type(overlap) is not int or
            max_chars <= 0 or not 0 <= overlap < max_chars):
        raise ValueError('invalid_chunk_budget')
    text = text.lstrip('\ufeff')
    stats = {'chapter_count': 0, 'clause_count': 0, 'topic_count': 0,
             'forced_split_count': 0, 'chunk_count': 0, 'max_chunk_chars': 0,
             'abbreviated_context_count': 0}
    if not text.strip():
        return AdaptiveSplitResult([], [], stats)
    lines = text.splitlines()
    protected = _protected(lines)
    boundaries = _boundaries(lines, protected)
    stats['chapter_count'] = len(boundaries)
    cap = max(1, min(160, max_chars // 3))
    caption_cap = max(1, min(64, max_chars // 4))
    topics = []
    headings = []
    condition = ''
    clause_parents = []
    caption = ''
    body = []
    heading_pending = False

    def flush():
        nonlocal body, caption, heading_pending
        value = '\n'.join(body).strip('\r\n')
        if value.strip() or caption or heading_pending:
            topics.append(_Topic(tuple(headings), condition, caption, value if value.strip() else ''))
            heading_pending = False
        body = []
        caption = ''

    for i, line in enumerate(lines):
        if i in boundaries:
            level = boundaries[i]
            # Consecutive ancestor headings belong with their descendant body.
            if any(part.strip() for part in body) or caption or (headings and level <= headings[-1][1]):
                flush()
            while headings and headings[-1][1] >= level:
                headings.pop()
            headings.append((i, level, line.strip()))
            heading_pending = True
            condition = ''
            clause_parents = []
        elif isolate_articles and i not in protected and _ARTICLE.match(_candidate(line)):
            # An article starts a new scope even when Word exports it as a paragraph.
            flush()
            condition = ''
            clause_parents = []
            body.append(line)
        elif i not in protected and _CLAUSE.match(_candidate(line)):
            if body and '\n'.join(body).strip().endswith((':', '：')):
                # A final colon introduces the condition, not every preceding
                # paragraph. Keep contiguous unfinished lines with it, stopping
                # only at a blank boundary or a completed sentence paragraph.
                # Ambiguous unfinished multi-line conditions are retained whole
                # and may fail the context budget rather than lose restrictions.
                start = len(body) - 1
                while start > 0:
                    previous = body[start - 1].rstrip()
                    if not previous or re.search(r'[。！？.!?；;][\"\'”’）)]?$', previous):
                        break
                    start -= 1
                condition_lines = body[start:]
                earlier = body[:start]
                if caption or any(part.strip() for part in earlier):
                    body = earlier
                    flush()
                introduction = '\n'.join(condition_lines).strip()
                intro_indent = min(_indent(part) for part in condition_lines if part.strip())
                # Replace groups at this indentation, keeping every shallower
                # outer restriction. Unlike a numbered parent, an introduction
                # also applies to sibling items at the introduction's level.
                clause_parents = [scope for scope in clause_parents if scope.indent < intro_indent]
                clause_parents.append(_Condition(intro_indent, introduction, True))
                if len(introduction) > max_chars:
                    raise ValueError('parent_context_too_large')
                body = []
            elif body or caption:
                flush()
            candidate = _candidate(line)
            indent = _indent(line)
            while clause_parents and (indent < clause_parents[-1].indent or
                                      (indent == clause_parents[-1].indent and not clause_parents[-1].inclusive)):
                clause_parents.pop()
            is_parent = False
            if candidate.rstrip().endswith((':', '：')):
                for following in range(i + 1, len(lines)):
                    next_line = lines[following]
                    if not next_line.strip():
                        continue
                    if following in boundaries or _indent(next_line) <= indent:
                        break
                    if following not in protected and _CLAUSE.match(_candidate(next_line)):
                        is_parent = True
                        break
            stats['clause_count'] += 1
            if is_parent:
                clause_parents.append(_Condition(indent, candidate.strip()))
            condition = '\n'.join(scope.text for scope in clause_parents)
            if len(condition) > max_chars:
                raise ValueError('parent_context_too_large')
            if is_parent:
                continue
            caption, first = _caption(_candidate(line), caption_cap)
            if first:
                body.append(first)
        else:
            body.append(line)
    flush()

    chunks = []
    warnings = []
    emitted_headings = set()

    def warn(value):
        if value not in warnings:
            warnings.append(value)

    def native_parts(value, budget):
        if split_long is None:
            raise ValueError('native_splitter_required')
        parts = split_long(value, budget, 0)
        if not parts or any(not p.strip() or len(p) > budget for p in parts):
            raise ValueError('native_splitter_budget_exceeded')
        return parts

    for topic in topics:
        # Nearest title gets priority in a deep hierarchy. Original headings
        # excluded/abbreviated from repeated context are emitted in full once.
        titles = []
        available = cap
        for _, _, title in reversed(topic.headings):
            if available <= 0:
                titles.append('')
                continue
            shortened = title[:available]
            titles.append(shortened)
            available -= len(shortened) + 1
        titles.reverse()
        for (identity, _, title), shortened in zip(topic.headings, titles, strict=True):
            if title != shortened:
                warn('context_abbreviated')
                stats['abbreviated_context_count'] += 1
                if identity not in emitted_headings:
                    chunks.extend(native_parts(title, max_chars))
            emitted_headings.add(identity)
        context = '\n'.join(t for t in titles if t)
        prefix = '\n'.join(p for p in (context, topic.condition, topic.caption) if p)
        # Do not turn an ordinary long title into an unbounded repeated prefix.
        if len(prefix) + 2 >= max_chars and topic.body:
            raise ValueError('parent_context_too_large' if topic.condition else 'heading_context_too_large')
        if not topic.body:
            if prefix:
                if len(prefix) > max_chars:
                    raise ValueError('parent_context_too_large' if topic.condition else 'heading_context_too_large')
                chunks.append(prefix)
            continue
        budget = max_chars - (len(prefix) + 2 if prefix else 0)
        # V3 normalizes leading paragraph whitespace. Restore the initial source
        # indentation after delegation, reserving it in the hard budget first;
        # expression-like '(1)print(...)' remains literal body, never a clause.
        initial_indent = re.match(r'^[ \t\u3000]*', topic.body)[0]
        native_budget = budget - len(initial_indent)
        if native_budget <= 0:
            raise ValueError('structured_unit_too_large')
        parts = split_structured(topic.body, max_chars=native_budget,
                                 overlap=min(overlap, native_budget - 1), separator=separator,
                                 split_long=split_long, list_continuation=True, isolate_headings=False)
        if parts and initial_indent and not parts[0].startswith(initial_indent):
            parts[0] = initial_indent + parts[0]
        if not parts or any(not p.strip() or len(p) > budget for p in parts):
            raise ValueError('native_splitter_budget_exceeded')
        if len(parts) > 1:
            stats['forced_split_count'] += 1
            warn('forced_topic_split')
        chunks.extend((prefix + '\n\n' if prefix else '') + part for part in parts)
    if not boundaries and not stats['clause_count']:
        warn('no_recognizable_structure')
    stats['topic_count'] = len(topics)
    stats['chunk_count'] = len(chunks)
    stats['max_chunk_chars'] = max(map(len, chunks), default=0)
    return AdaptiveSplitResult(chunks, warnings, stats)
