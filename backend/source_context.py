"""Source-only reading context; never rewrites extracted text or assigns work."""
import base64
import re
from collections import defaultdict
from .pdf import serialized_pdf


def reading_units(source):
    from .layout import source_layout
    layout = source_layout(source)
    by_id = {p.id: p for p in source.passages}
    groups = defaultdict(list)
    sections = {}
    section = 'instructions'
    for pid in layout['passage_order']:
        p = by_id[pid]
        text = p.text.strip()
        # Only explicit section headings change role; ordinary prose cannot.
        if re.match(r'^\d+(?:\.\d+)*[.)]?\s+\S', text) and len(text) < 100:
            if re.search(r'\b(background|resources|references|learning objectives)\b', text, re.I):
                section = 'learning' if 'learning objectives' in text.lower() else 'background'
            elif re.search(r'\b(the problem|what you will build|test cases|what to submit|visualizing|implementation|requirements|deliverables)\b', text, re.I):
                section = 'instructions'
        sections[pid] = section
        groups[(p.page, p.block)].append(pid)
    units = [{'id': f'unit:p{page}-b{block}', 'page': page, 'passage_ids': ids,
              'role': sections[ids[0]], 'kind': 'source_block'}
             for (page, block), ids in groups.items()]
    units += [{'id': f'table-row-{i}', 'page': row['page'],
               'passage_ids': row['passage_ids'], 'role': 'instructions', 'kind': 'geometric_row'}
              for i, row in enumerate(layout['rows'])]
    return units, sections


def is_code_or_label(text):
    text = text.strip()
    return bool(re.match(r'^(?:%|//|#\s|[\w]+\s*\([^)]*[,()]|[}\];]|\w+\s*:-)', text))


def context_refs(source, owned):
    """Include neighbouring lines/columns as context, never as owned work."""
    units, _ = reading_units(source)
    ids = {r.passage_id for r in owned}
    context = set()
    for unit in units:
        if ids.intersection(unit['passage_ids']):
            context.update(unit['passage_ids'])
    from .models import SourceRange
    return [SourceRange(passage_id=p.id, start=0, end=len(p.text))
            for p in source.passages if p.id in context - ids]


@serialized_pdf
def visual_pages(source, path):
    """Inspect tables/columns and flagged geometry as well as image content."""
    import pymupdf
    pages = {p.page for p in source.passages if p.unreliable or p.source_kind != 'text'}
    pages.update(p.number for p in source.pages if any('images' in w for w in p.warnings))
    from .layout import source_layout, GENERIC
    pages.update(f['page'] for f in source_layout(source)['findings'])
    pages.update(p.number for p in source.pages if any(any(g in w for g in GENERIC) for w in p.warnings))
    if not pages:
        return []
    # Reject instead of silently dropping visual evidence on huge documents.
    if len(pages) > 20:
        raise ValueError('More than 20 pages require visual analysis. Split the PDF into smaller assignments; no pages were silently omitted.')
    with pymupdf.open(path) as doc:
        return [{'page': n, 'data_url': 'data:image/png;base64,' + base64.b64encode(
            doc[n-1].get_pixmap(matrix=pymupdf.Matrix(1.5, 1.5)).tobytes('png')).decode()}
            for n in sorted(pages)]
