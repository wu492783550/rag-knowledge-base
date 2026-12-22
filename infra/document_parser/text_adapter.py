"""Text adapter shared by the ingestion worker and the standalone service."""
import hashlib

if __package__:
    from .publish_quality import PublicationQuality
else:
    from publish_quality import PublicationQuality


def parse_text(data, *, schema_version, renderer_version, localized_quality):
    markdown = data.decode('utf-8-sig', errors='replace' if localized_quality else 'strict')
    sources = []
    start = 0
    headings = []
    for number, line in enumerate(markdown.splitlines(keepends=True), 1):
        end = start + len(line)
        content = line.strip()
        if content:
            marker, _, title = content.partition(' ')
            if title and 1 <= len(marker) <= 6 and set(marker) == {'#'}:
                level = len(marker)
                headings = [(depth, name) for depth, name in headings if depth < level]
                headings.append((level, title.strip()))
            sources.append({
                'start': start, 'end': end, 'line': number,
                'heading_path': [name for _, name in headings],
            })
        start = end
    parsed = {
        'schema_version': schema_version, 'renderer_version': renderer_version,
        'ready_for_indexing': True, 'markdown': markdown,
        'source_sha256': hashlib.sha256(data).hexdigest(), 'sources': sources,
    }
    if localized_quality:
        check = PublicationQuality()
        for item in sources:
            check.add(str(item['line']), markdown[item['start']:item['end']])
        quality = check.assess([])
        parsed['publication_quality'] = quality
        parsed['ready_for_indexing'] = quality['accepted']
        if not quality['accepted']:
            parsed['review_reasons'] = ['text_quality_review']
    return parsed
