"""Build deterministic raster PDF cases and time the parser bridge on identical inputs."""
import argparse
import json
import subprocess
import sys
from pathlib import Path
from time import perf_counter

import pymupdf


def scanned_case(name):
    with pymupdf.open() as native, pymupdf.open() as scan:
        page = native.new_page(width=420, height=480)
        if name == 'ordinary':
            page.insert_text((30, 60), 'Delivery instructions for warehouse staff.', fontsize=14)
        else:
            rows = {
                'headers': [['Item', 'Sales'], ['', 'East', 'West'], ['Alpha', '120', '250']],
                'merged': [['Group', 'Item', 'Quantity'], ['North', 'Alpha', '120'], ['', 'Beta', '250']],
                'misplaced': [['Item', 'Amount (USD)', 'Count'], ['Alpha', '120', '2'],
                              ['Beta', '3', '250'], ['Total', '370', '5']],
            }[name]
            xs = [30, 145, 278, 395]
            ys = [70 + 36*r for r in range(len(rows)+1)]
            for r, y in enumerate(ys):
                skip = (name == 'headers' and r == 1) or (name == 'merged' and r == 2)
                page.draw_line((xs[int(skip)], y), (xs[-1], y))
            for c, x in enumerate(xs):
                y = ys[1] if name == 'headers' and c == 2 else ys[0]
                page.draw_line((x, y), (x, ys[-1]))
            for r, row in enumerate(rows):
                for c, value in enumerate(row):
                    if value:
                        page.insert_text((xs[c]+8, ys[r]+23), value, fontsize=13)
        target = scan.new_page(width=420, height=480)
        target.insert_image(target.rect, stream=page.get_pixmap(matrix=pymupdf.Matrix(2, 2)).tobytes('png'))
        return scan.tobytes()


def score_cells(name, result):
    sources = result.get('sources', [])
    cells = {(c['page'], c['row'], c['col']): c for s in sources for c in s.get('table_cells') or []}
    if name == 'contract23':
        return {'located_cells': sum(len(s.get('table_cells') or []) for s in sources)}
    if name == 'ordinary':
        return {'spurious_tables': sum(s['kind'] == 'table' for s in sources)}
    labels = {
        'headers': [('Item', 2, 1), ('Sales', 1, 2), ('East', 1, 1), ('West', 1, 1)],
        'merged': [('Group', 1, 1), ('Item', 1, 1), ('Quantity', 1, 1)],
        'misplaced': [('Item', 1, 1), ('Amount (USD)', 1, 1), ('Count', 1, 1)],
        'continued': [('Equipment', 1, 1), ('Interval', 1, 1)] * 2,
    }[name]
    positions = ([(1, 0, 0), (1, 0, 1), (1, 1, 1), (1, 1, 2)] if name == 'headers' else
                 [(p, 0, c) for p in (1, 2) for c in (0, 1)] if name == 'continued' else
                 [(1, 0, c) for c in range(len(labels))])
    geometry = exact = 0
    for position, (label, height, width) in zip(positions, labels, strict=True):
        cell = cells.get(position, {})
        correct = bool(cell.get('bbox') and cell.get('is_header') and
                       (cell['rowspan'], cell['colspan']) == (height, width))
        geometry += correct
        exact += correct and cell['text'] == label
    scores = dict(headers=len(labels), header_geometry=geometry, header_text=exact)
    numbers = {
        'headers': [(2, 1, '120'), (2, 2, '250')],
        'merged': [(1, 2, '120'), (2, 2, '250')],
        'misplaced': [(1, 1, '120'), (1, 2, '2'), (2, 1, '3'), (2, 2, '250'), (3, 1, '370'), (3, 2, '5')],
    }.get(name, [])
    scores['numbers'] = len(numbers)
    scores['numeric_transcriptions'] = sum(cells.get((1, r, c), {}).get('text') == value for r, c, value in numbers)
    return scores


def run():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('directory', type=Path)
    cli.add_argument('bridge', type=Path)
    cli.add_argument('label')
    cli.add_argument('--config', required=True)
    cli.add_argument('--scan-tables', action='store_true')
    cli.add_argument('--verify-table-cells', action='store_true')
    options = cli.parse_args()
    directory = options.directory
    directory.mkdir(exist_ok=True, parents=True)
    for name in ('headers', 'merged', 'misplaced', 'ordinary', 'continued', 'contract23'):
        path = directory / (name + '.pdf')
        if not path.exists():
            if name == 'contract23':
                continue
            if name == 'continued':
                from document_parser_samples import continued_table_pdf
                path.write_bytes(continued_table_pdf())
            else:
                path.write_bytes(scanned_case(name))
        flags = ['--table-review-preview', '--continuous-pdf-tables', '--prefer-light-pdf',
                 '--scan-pdf', '--rotate-empty-scan']
        if options.verify_table_cells:
            flags.append('--verify-table-cells')
        if options.scan_tables:
            flags.append('--scan-tables')
        out = directory / (options.label + '-' + name + '.json')
        started = perf_counter()
        with path.open('rb') as source:
            subprocess.run([sys.executable, '-B', str(options.bridge.resolve()), '--config', options.config,
                            *flags, '.pdf', str(out.resolve())], stdin=source, check=True)
        result = json.loads(out.read_bytes())
        print(json.dumps(dict(case=name, seconds=round(perf_counter()-started, 2), **score_cells(name, result),
                              error=result.get('code'), tables=sum(s['kind']=='table' for s in result.get('sources', []))),
                         ensure_ascii=True), flush=True)


if __name__ == '__main__':
    run()

