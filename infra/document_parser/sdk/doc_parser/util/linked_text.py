"""Include hyperlink destinations without depending on Markdown link syntax."""


def with_links(text, links):
    urls = list(dict.fromkeys(link.url for link in links if link.url and link.url not in text))
    return text + ''.join(f' ({url})' for url in urls)


def with_span_links(text, spans):
    result, pending, end = [], [], 0
    for span in sorted((s for s in spans if s.link and s.link.url), key=lambda s: s.start):
        if span.start < end or not 0 <= span.start < span.end <= len(text) or text[span.start:span.end] != span.text:
            pending.append(span.link)
            continue
        result.extend([text[end:span.start], with_links(text[span.start:span.end], [span.link])])
        end = span.end
    result.append(text[end:])
    return with_links(''.join(result), pending)
