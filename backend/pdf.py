"""The source coordinate system.

Everything in the app that points at the document -- highlights, previews,
annotations, exported briefs, the manifest -- resolves through the character
ranges produced here. There is exactly one coordinate space and it is:

  * unrotated: page rotation is applied separately, at display time
  * crop-relative: measured from the crop box, not the media box
  * in PDF points, never pixels

If a second coordinate space creeps in, highlights drift. That is the whole
reason this file exists on its own.

A source range is (passage_id, start, end) where start/end index into
passage.text as Python string offsets, i.e. Unicode code points. Every
character also carries its quad, so a highlight follows the real glyph
orientation instead of a bounding box.
"""
import hashlib
import io
import math
import re
import unicodedata
import zipfile
import html
import threading
import json
from collections import defaultdict
from functools import wraps
from pathlib import Path

import pymupdf as fitz

from .models import (Character, Word, Passage, Source, PageInfo, SourceRange,
                     Revision, Requirement)

MAX_BYTES = 30 * 1024 * 1024
MAX_PAGES = 100
MAX_CHARS = 350_000

# PyMuPDF is not thread safe. The server handles uploads and exports in
# worker threads, so every entry point that touches a document goes through
# this lock. It is re-entrant because export_zip calls helpers that are
# themselves serialized.
PDF_LOCK = threading.RLock()


def serialized_pdf(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        with PDF_LOCK:
            return fn(*args, **kwargs)
    return wrapped


class PDFError(ValueError):
    """Something about the document itself is wrong; the user can fix it."""


@serialized_pdf
def prepare_upload(data: bytes):
    """Return (pdf bytes, kind).

    PDFs are kept byte for byte -- the hash of the uploaded file is what the
    whole app treats as the source of truth. A single PNG or JPEG is wrapped
    in a one-page PDF so the rest of the pipeline only has to know about PDFs.
    """
    if len(data) > MAX_BYTES:
        raise PDFError('Document exceeds the 30 MB upload limit.')

    if data.lstrip().startswith(b'%PDF-'):
        return data, 'pdf'

    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        kind = 'png'
    elif data.startswith(b'\xff\xd8\xff'):
        kind = 'jpeg'
    else:
        kind = None
    if not kind:
        raise PDFError('Upload a PDF, PNG or JPEG assignment.')

    try:
        with fitz.open(stream=data, filetype=kind) as image:
            info = image[0].rect
            profile = image[0].get_image_info()[0]
            if not profile or profile['width'] * profile['height'] > 50_000_000:
                raise PDFError('Image is too large. Use an image below 50 megapixels.')

            # Fit the image to something page-sized without changing the
            # aspect ratio, otherwise a phone photo becomes a 4000pt page.
            with fitz.open() as doc:
                scale = min(1, 842 / max(info.width, info.height))
                page = doc.new_page(width=info.width * scale, height=info.height * scale)
                page.insert_image(page.rect, stream=data)
                return doc.tobytes(deflate=True), 'image'
    except PDFError:
        raise
    except Exception as exc:
        raise PDFError('This image is damaged or unsupported. Upload a fresh PNG or JPEG.') from exc


def points(quad):
    """Quad as JSON-friendly points, in the order upper-left, UR, LL, LR."""
    corners = [quad.ul, quad.ur, quad.ll, quad.lr]
    return [[float(p.x), float(p.y)] for p in corners]


@serialized_pdf
def extract(data: bytes) -> Source:
    if len(data) > MAX_BYTES:
        raise PDFError("PDF exceeds the 30 MB upload limit.")
    if not data.lstrip().startswith(b"%PDF-"):
        raise PDFError("Upload a valid PDF file.")

    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise PDFError("This PDF is damaged or unsupported. Save a fresh PDF and try again.") from exc

    with doc:
        if doc.is_encrypted or (doc.metadata and doc.metadata.get("encryption")):
            raise PDFError("Encrypted PDFs are unsupported. Upload an unencrypted copy.")
        if not 0 < len(doc) <= MAX_PAGES:
            raise PDFError("PDF must contain 1 to 100 pages.")

        passages = []
        pages = []
        warnings = []

        if doc.is_repaired:
            warnings.append("PDF required structural repair; review every page against the source.")

        total = 0
        ocr_pages = 0

        for pi, page in enumerate(doc):
            pwarnings = []

            # Huge pages break the preview maths and are almost always a
            # plotting export rather than an assignment.
            if (page.rect.width > 3000 or page.rect.height > 3000
                    or page.rect.get_area() > 6_000_000):
                raise PDFError(
                    "Unsupported page dimensions. Save the assignment on standard-size pages "
                    "(maximum 3,000 PDF points per side).")

            raw = page.get_text("rawdict", sort=False)
            images = []
            for item in page.get_image_info():
                images.append(fitz.Rect(item['bbox']))
            drawings = page.get_drawings()
            native_text = page.get_text().strip()

            # Partial OCR keeps whatever native text exists. Full OCR is only
            # for scans or pages where the text was turned into outlines.
            if images or (not native_text and drawings):
                ocr_pages += 1
                if ocr_pages > 20:
                    raise PDFError(
                        'This document needs image recognition on more than 20 pages. '
                        'Split it into smaller assignments; no pages were omitted.')
                rotation = page.rotation
                try:
                    # OCR has to run in the same unrotated space as the
                    # annotations, or every highlight on a rotated scan is
                    # offset by 90 degrees.
                    page.set_rotation(0)
                    textpage = page.get_textpage_ocr(
                        language='eng', dpi=200, full=not bool(native_text))
                    raw = page.get_text('rawdict', textpage=textpage, sort=False)
                except Exception:
                    # Not fatal: the visual anchors below still let the model
                    # look at the original image region.
                    pwarnings.append(
                        'Automatic text recognition was unavailable. Inspect the original '
                        'image regions during visual analysis.')
                finally:
                    page.set_rotation(rotation)

            count = 0

            for bi, block in enumerate(raw["blocks"]):
                if block["type"] != 0:
                    continue

                for li, line in enumerate(block["lines"]):
                    pid = f"p{pi + 1}-b{bi}-l{li}"
                    chars = []

                    for span in line["spans"]:
                        glyphless = 'glyphless' in span.get('font', '').lower()
                        for ch in span["chars"]:
                            # GlyphLessFont metrics do not describe the real
                            # glyph ascenders. Recovering quads from them
                            # skews horizontal OCR lines, so those keep the
                            # plain box quad.
                            if glyphless:
                                quad = fitz.Rect(ch['bbox']).quad
                            else:
                                quad = fitz.recover_char_quad(line["dir"], span, ch)
                            chars.append(Character(
                                id=f"{pid}-c{len(chars)}",
                                text=ch["c"],
                                bbox=list(ch["bbox"]),
                                quad=points(quad),
                            ))

                    original = ""
                    for c in chars:
                        original += c.text
                    if not original.strip():
                        continue

                    # Offsets index Unicode code points, exactly like Python
                    # slices. If a "character" is not one code point, the
                    # whole offset scheme breaks, so fail loudly.
                    for c in chars:
                        if len(c.text) != 1:
                            raise PDFError(
                                "Unsupported character encoding; source offsets cannot be "
                                "represented reliably.")

                    is_ocr = False
                    for span in line['spans']:
                        if 'glyphless' in span.get('font', '').lower():
                            is_ocr = True
                            break

                    unreliable = False
                    if '\ufffd' in original or '\x00' in original:
                        unreliable = True
                    if line["dir"] != (1.0, 0.0):
                        unreliable = True
                    if unreliable:
                        pwarnings.append("Unusual glyphs or text direction; verify the visual excerpts.")

                    # Words are only used to snap splits to a real boundary.
                    words = []
                    for wi, match in enumerate(re.finditer(r"\S+", original)):
                        bbox = fitz.Rect(chars[match.start()].bbox)
                        for c in chars[match.start():match.end()]:
                            bbox |= fitz.Rect(c.bbox)
                        words.append(Word(
                            id=f"{pid}-w{wi}",
                            text=match.group(),
                            start=match.start(),
                            end=match.end(),
                            bbox=list(bbox),
                        ))

                    bbox = fitz.Rect(line["bbox"])
                    passages.append(Passage(
                        id=pid,
                        page=pi + 1,
                        block=bi,
                        order=len(passages),
                        text=original,
                        analysis_text=unicodedata.normalize("NFKC", original),
                        bbox=list(bbox),
                        display_bbox=list(bbox * page.rotation_matrix),
                        chars=chars,
                        words=words,
                        unreliable=unreliable,
                        source_kind='ocr' if is_ocr else 'text',
                    ))
                    count += len(chars)
                    total += len(chars)
                    if total > MAX_CHARS:
                        raise PDFError(
                            "PDF exceeds 350,000 extracted characters. Use a smaller "
                            "assignment; nothing was truncated.")

            # Visual anchors. These are labels, never quotations: they carry
            # the coordinates of a diagram, table or formula region that has
            # no legible text, so the model can still assign it.
            regions = list(images)
            if drawings:
                regions += list(page.cluster_drawings(drawings=drawings))

            seen = []
            for box in regions:
                crop = fitz.Rect(0, 0, page.cropbox.width, page.cropbox.height)
                box = fitz.Rect(box) & crop

                # Skip slivers, and anything already covered by a previous
                # region to 95% -- overlapping anchors just confuse things.
                if box.width < 24 or box.height < 18:
                    continue
                covered = False
                for old in seen:
                    if (box & old).get_area() >= box.get_area() * .95:
                        covered = True
                        break
                if covered:
                    continue

                seen.append(box)
                pid = f'p{pi + 1}-visual-{len(seen)}'
                label = f'[Visual region {len(seen)} on page {pi + 1}]'
                quad = points(box.quad)
                chars = []
                for i, ch in enumerate(label):
                    chars.append(Character(
                        id=f'{pid}-c{i}', text=ch, bbox=list(box), quad=quad))
                passages.append(Passage(
                    id=pid,
                    page=pi + 1,
                    block=100000 + len(seen),
                    order=len(passages),
                    text=label,
                    analysis_text=label,
                    bbox=list(box),
                    display_bbox=list(box * page.rotation_matrix),
                    chars=chars,
                    words=[],
                    source_kind='visual',
                ))

            if any(p.page == pi + 1 and p.source_kind == 'ocr' for p in passages):
                pwarnings.append(
                    'Recognized text is an OCR reading aid; verify wording and symbols '
                    'against the original image excerpts.')
            if seen:
                pwarnings.append(
                    'Visual image or diagram regions are included for automatic inspection '
                    'against the original.')
            if not count and not seen:
                pwarnings.append(
                    'No readable text or visual content found on this page; check whether it '
                    'is intentionally blank.')
            if drawings:
                pwarnings.append(
                    "Page contains vector graphics or tables; review visual structure and "
                    "formula meaning.")

            # Reading order is a heuristic and only ever produces a warning.
            # It never rewrites the order the PDF gave us.
            page_passages = [p for p in passages if p.page == pi + 1]
            for passage in page_passages:
                if passage.bbox[0] > page.cropbox.width * .48:
                    pwarnings.append("Possible columns or table cells; check source order and context references.")
                    break

            pwarnings = list(dict.fromkeys(pwarnings))
            for warning in pwarnings:
                warnings.append(f"Page {pi + 1}: {warning}")

            pages.append(PageInfo(
                number=pi + 1,
                width=page.rect.width,
                height=page.rect.height,
                rotation=page.rotation,
                cropbox=list(page.cropbox),
                warnings=pwarnings,
            ))

        if not passages:
            raise PDFError(
                "No readable text or image content found. Upload a nonblank PDF or a clear "
                "image of the assignment.")

        return Source(
            sha256=hashlib.sha256(data).hexdigest(),
            pages=pages,
            passages=passages,
            warnings=warnings,
        )


def range_chars(source: Source, ref: SourceRange):
    """Resolve a range to (passage, list of characters). Raises on bad input."""
    passage = None
    for candidate in source.passages:
        if candidate.id == ref.passage_id:
            passage = candidate
            break
    if passage is None or not 0 <= ref.start < ref.end <= len(passage.chars):
        raise ValueError(f"Invalid source range: {ref.passage_id} [{ref.start}:{ref.end}]")
    return passage, passage.chars[ref.start:ref.end]


def manifest_text(source, ref):
    p, _ = range_chars(source, ref)
    key = {'text': 'text', 'ocr': 'recognized_text', 'visual': 'region_label'}[p.source_kind]
    return {'source_kind': p.source_kind, key: exact_text(source, ref)}


def exact_text(source: Source, ref: SourceRange):
    p, _ = range_chars(source, ref)
    return p.text[ref.start:ref.end]


def range_quad(source: Source, ref: SourceRange):
    """One quad covering a range, oriented like the first real glyph.

    Projecting every glyph corner into the first glyph's local axes keeps
    superscripts, mixed font sizes and rotated text inside one highlight
    instead of a fat axis-aligned box.
    """
    _, chars = range_chars(source, ref)

    first = None
    for c in chars:
        if math.dist(c.quad[0], c.quad[1]) > .0001:
            first = c
            break
    if first is None:
        return fitz.Rect(chars[0].bbox).quad

    ul, ur, ll, _ = first.quad
    length = math.hypot(ur[0] - ul[0], ur[1] - ul[1])
    ux = (ur[0] - ul[0]) / length
    uy = (ur[1] - ul[1]) / length
    vx = -uy
    vy = ux

    corners = []
    for c in chars:
        for pt in c.quad:
            corners.append(pt)

    us = []
    vs = []
    for x, y in corners:
        us.append(x * ux + y * uy)
        vs.append(x * vx + y * vy)

    def to_point(u, v):
        return (u * ux + v * vx, u * uy + v * vy)

    return fitz.Quad([
        to_point(min(us), min(vs)),
        to_point(max(us), min(vs)),
        to_point(min(us), max(vs)),
        to_point(max(us), max(vs)),
    ])


def ordered_refs(source, refs):
    from .layout import source_layout
    order = {}
    for i, pid in enumerate(source_layout(source)['passage_order']):
        order[pid] = i
    return sorted(refs, key=lambda r: (order[r.passage_id], r.start, r.end))


def rgb(color):
    return tuple(int(color[i:i + 2], 16) / 255 for i in (1, 3, 5))


@serialized_pdf
def preview(path: Path, page_number: int):
    with fitz.open(path) as doc:
        page = doc[page_number - 1]
        return page.get_pixmap(matrix=fitz.Matrix(1.5, 1.5), alpha=False).tobytes("png")


def region_image(doc, source, ref):
    passage, _ = range_chars(source, ref)
    page = doc[passage.page - 1]
    q = range_quad(source, ref)
    # get_pixmap's clip is in rotated page space, unlike annotations and
    # extraction, which both use the unrotated space.
    clip = (q.rect * page.rotation_matrix) & page.rect
    if clip.is_empty or clip.width < .1 or clip.height < .1:
        raise PDFError("A selected source range lies outside the visible crop. Review source boundaries.")
    png = page.get_pixmap(matrix=fitz.Matrix(2, 2), clip=clip, alpha=False).tobytes("png")
    return png, clip


def excerpt_groups(source, refs):
    """Group nearby refs into regions so formulas and tables stay intact.

    Selected text is not copied: the region is cropped from the original, so
    a matrix keeps its layout and unselected neighbours do not leak in.
    """
    groups = []
    seen = set()

    for ref in ordered_refs(source, refs):
        key = (ref.passage_id, ref.start, ref.end)
        if key in seen:
            continue
        seen.add(key)

        p, _ = range_chars(source, ref)
        box = range_quad(source, ref).rect

        if groups and groups[-1][0] == p.page:
            union = groups[-1][2]
            # Same page and vertically close: treat as one excerpt.
            if box.y0 <= union.y1 + 28 and box.y1 >= union.y0 - 28:
                groups[-1][1].append(ref)
                groups[-1][2] |= box
                continue

        groups.append([p.page, [ref], fitz.Rect(box)])

    return groups


def region_group_image(doc, source, refs):
    """Crop one group, with only the selected parts visible.

    Everything inside the union box is painted white first and then the
    selected clips are copied back, so text that sits between two selected
    words on the same line does not sneak into the excerpt.
    """
    first, _ = range_chars(source, refs[0])
    page = doc[first.page - 1]
    rotation = page.rotation

    try:
        # Briefs read better upright. Only this in-memory copy changes; the
        # stored original and the highlighted PDF keep their rotation.
        page.set_rotation(0)

        clips = []
        for ref in refs:
            p, _ = range_chars(source, ref)
            if p.page != first.page:
                raise PDFError("Source-region excerpts cannot mix pages.")
            clip = range_quad(source, ref).rect
            if p.source_kind == 'ocr':
                # OCR's approximate glyph widths can trim the last letter, so
                # give the region a small margin and let the ink back in.
                clip = fitz.Rect(clip.x0 - 2, clip.y0 - 2, clip.x1 + 4, clip.y1 + 2)
            clip &= page.rect
            if clip.is_empty or clip.width < .1 or clip.height < .1:
                raise PDFError("A selected source range lies outside the visible crop. Review source boundaries.")
            clips.append(clip)

        union = fitz.Rect(clips[0])
        for clip in clips[1:]:
            union |= clip

        matrix = fitz.Matrix(2, 2)
        original = page.get_pixmap(matrix=matrix, clip=union, alpha=False)
        masked = fitz.Pixmap(fitz.csRGB, original.irect, False)
        masked.clear_with(255)
        for clip in clips:
            masked.copy(original, (clip * matrix).irect)

        return masked.tobytes("png"), union
    finally:
        page.set_rotation(rotation)


@serialized_pdf
def export_zip(path: Path, source: Source, rev: Revision, revision_number: int) -> bytes:
    members = {}
    for member in rev.members:
        members[member.id] = member

    out = io.BytesIO()

    with fitz.open(path) as original, fitz.open(path) as highlighted, \
            zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:

        # What gets highlighted on the annotated PDF. In v3 the classifications
        # are the source of truth, so they drive the colours and the owner is
        # inferred from whoever owns the accountable task.
        highlight_records = rev.requirements
        if rev.format_version == 3:
            highlight_records = []
            for classification in rev.classifications:
                owners = set()
                for requirement in rev.requirements:
                    if not requirement.owner:
                        continue
                    for task in requirement.tasks:
                        if task.id in classification.task_ids:
                            owners.add(requirement.owner)
                if len(owners) == 1:
                    owner = next(iter(owners))
                else:
                    owner = None

                if classification.category == 'context':
                    category = 'context'
                elif owner is None:
                    category = 'shared'
                else:
                    category = 'assignable'
                highlight_records.append(Requirement(
                    id=classification.id, category=category, owner=owner,
                    refs=classification.refs, effort=1))

        for requirement in highlight_records:
            if requirement.category == "context":
                continue

            owner = members.get(requirement.owner)
            if owner:
                color = rgb(owner.color)
                name = owner.name
            else:
                color = (.55, .58, .61)
                name = "Shared instructions"

            for ref in requirement.refs:
                p, _ = range_chars(source, ref)
                annotation_page = highlighted[p.page - 1]
                annot = annotation_page.add_highlight_annot(range_quad(source, ref))
                annot.set_colors(stroke=color)
                annot.set_info(
                    title=name,
                    subject=f"{requirement.id} | revision {revision_number}",
                    content=exact_text(source, ref),
                )
                annot.update(opacity=.32)

        # Append the legend rather than inserting it, so every original page
        # reference stays exactly where it was.
        legend = highlighted.new_page(width=595, height=842)
        legend.insert_text((44, 56), "Project Organizer | allocation legend", fontsize=18)
        legend.insert_text(
            (44, 82),
            f"Approved revision {revision_number} | original pages 1-{len(original)}",
            fontsize=11)

        y = 126
        for member in rev.members:
            legend.draw_rect(fitz.Rect(44, y - 12, 62, y + 3),
                             fill=rgb(member.color), color=rgb(member.color))
            legend.insert_htmlbox(fitz.Rect(74, y - 20, 540, y + 12),
                                  _escape(member.name), css="* { font-size: 12pt; }")
            y += 32

        legend.draw_rect(fitz.Rect(44, y - 12, 62, y + 3),
                         fill=(.55, .58, .61), color=(.55, .58, .61))
        legend.insert_text((74, y), "Shared instructions", fontsize=12)

        archive.writestr("highlighted-assignment.pdf", highlighted.tobytes(garbage=4, deflate=True))

        for member in rev.members:
            with fitz.open() as brief:
                page_holder = {'page': None, 'cursor': 0}

                def new_page():
                    page = brief.new_page(width=595, height=842)
                    page.draw_rect(fitz.Rect(0, 0, 595, 12),
                                   fill=rgb(member.color), color=rgb(member.color))
                    page.insert_htmlbox(fitz.Rect(40, 30, 555, 90), _escape(member.name),
                                        css="* { font-family: sans-serif; font-size: 22pt; }")
                    page.insert_text((40, 106),
                                     f"Approved revision {revision_number} | source excerpts",
                                     fontsize=10, color=(.35, .38, .42))
                    cursor = 134
                    if rev.project_deadline:
                        page.insert_text((40, 122), f"Project deadline: {rev.project_deadline}", fontsize=10)
                        cursor = 150
                    page_holder['page'] = page
                    page_holder['cursor'] = cursor

                assigned = []
                for requirement in rev.requirements:
                    if requirement.category == "assignable" and requirement.owner == member.id:
                        assigned.append(requirement)

                shared = []
                for requirement in rev.requirements:
                    if requirement.category == "shared":
                        shared.append(requirement)

                new_page()

                # Context needed to understand the assigned passages travels
                # with them; the member should not have to go find the rules.
                sections = []
                assigned_refs = []
                for requirement in assigned:
                    assigned_refs.extend(requirement.refs)
                    assigned_refs.extend(requirement.context_refs)
                sections.append(("Assigned source passages", assigned_refs))

                shared_refs = []
                for requirement in shared:
                    shared_refs.extend(requirement.refs)
                    shared_refs.extend(requirement.context_refs)
                sections.append(("Shared instructions", shared_refs))

                for heading, refs in sections:
                    if not refs:
                        continue

                    page = page_holder['page']
                    cursor = page_holder['cursor']
                    if cursor > 710:
                        new_page()
                        page = page_holder['page']
                        cursor = page_holder['cursor']

                    page.insert_text((40, cursor), heading, fontsize=13)
                    cursor += 25

                    for page_number, group, _ in excerpt_groups(source, refs):
                        image, clip = region_group_image(original, source, group)

                        # Keep selected regions in their original relative
                        # positions, but never wider than the text column.
                        available = 800 - cursor - 40 if cursor <= 200 else 580
                        scale = min(1.15, 515 / clip.width, available / clip.height)
                        w = clip.width * scale
                        h = clip.height * scale

                        if cursor + h + 40 > 800:
                            new_page()
                            page = page_holder['page']
                            cursor = page_holder['cursor']

                        page.insert_text((40, cursor), f"Source page {page_number}",
                                         fontsize=9, color=(.4, .43, .47))
                        cursor += 12
                        page.insert_image(fitz.Rect(40, cursor, 40 + w, cursor + h), stream=image)
                        cursor += h + 18
                        page_holder['cursor'] = cursor

                archive.writestr(f"brief-{member.id}.pdf",
                                 brief.tobytes(garbage=4, deflate=True))

        # Audit manifest. Every quotation in it is resolved from the immutable
        # source, so the manifest can never disagree with the document.
        manifest = {
            "revision": revision_number,
            "project_deadline": rev.project_deadline,
            "source_sha256": source.sha256,
            "members": [m.model_dump() for m in rev.members],
            "format_version": rev.format_version,
            "planning": {
                "visual_assessments": [a.model_dump() for a in rev.visual_assessments],
                "rubric_version": rev.rubric_version,
                "prompt_version": rev.prompt_version,
                "assumptions": rev.assumptions,
                "classifications": [c.model_dump() for c in rev.classifications],
                "issues": [i.model_dump() for i in rev.planning_issues],
                "allocation": rev.allocation,
                "dependencies": [d.model_dump() for d in rev.dependencies],
            },
            "requirements": [],
        }

        for requirement in rev.requirements:
            refs = []
            for ref in requirement.refs:
                entry = ref.model_dump()
                entry.update(manifest_text(source, ref))
                entry['page'] = range_chars(source, ref)[0].page
                entry['quad'] = points(range_quad(source, ref))
                refs.append(entry)

            context_refs = []
            for ref in requirement.context_refs:
                entry = ref.model_dump()
                entry.update(manifest_text(source, ref))
                context_refs.append(entry)

            manifest["requirements"].append({
                "id": requirement.id,
                "category": requirement.category,
                "owner": requirement.owner,
                "title": requirement.title,
                "description": requirement.description,
                "deliverables": [d.model_dump() for d in requirement.deliverables],
                "tasks": [t.model_dump() for t in requirement.tasks],
                "scope": requirement.scope,
                "selected": requirement.selected,
                "effort": requirement.effort,
                "owner_locked": requirement.owner_locked,
                "refs": refs,
                "context_refs": context_refs,
            })

        archive.writestr("source-manifest.json",
                         json.dumps(manifest, ensure_ascii=False, indent=2))

    return out.getvalue()


def _escape(text):
    return html.escape(text)


def assigned_ranges(rev, requirement):
    """The parts of a package's range that are actually this member's work.

    Shared rules and context get excluded first, so a member's PDF does not
    colour the submission rules as if they were their own assignment.
    """
    if rev.format_version == 3:
        excluded = []
        for classification in rev.classifications:
            if classification.category in ('shared', 'context'):
                excluded.extend(classification.refs)
    else:
        excluded = []
        for r in rev.requirements:
            if r.category in ('shared', 'context'):
                excluded.extend(r.refs)

    result = []
    for ref in requirement.refs:
        spans = [(ref.start, ref.end)]

        for other in excluded:
            if other.passage_id != ref.passage_id:
                continue
            pieces = []
            for start, end in spans:
                pieces.append((start, min(end, other.start)))
                pieces.append((max(start, other.end), end))
            spans = []
            for piece in pieces:
                if piece[0] < piece[1]:
                    spans.append(piece)

        for a, b in spans:
            result.append(SourceRange(passage_id=ref.passage_id, start=a, end=b))

    return result


@serialized_pdf
def member_pdf(path: Path, source: Source, rev: Revision, revision_number: int, member_id: str) -> bytes:
    """The full original, with only this member's active work highlighted."""
    member = None
    for candidate in rev.members:
        if candidate.id == member_id:
            member = candidate
    if member is None:
        raise KeyError(member_id)

    with fitz.open(path) as doc:
        seen = set()

        for task in rev.requirements:
            if task.category != 'assignable' or task.owner != member_id or not task.selected:
                continue
            for ref in assigned_ranges(rev, task):
                key = (ref.passage_id, ref.start, ref.end)
                if key in seen:
                    continue
                seen.add(key)

                p, _ = range_chars(source, ref)
                annotation_page = doc[p.page - 1]
                annot = annotation_page.add_highlight_annot(range_quad(source, ref))
                annot.set_colors(stroke=rgb(member.color))
                annot.set_info(
                    title=member.name,
                    subject=f'{task.id} | published revision {revision_number}',
                    content=exact_text(source, ref),
                )
                annot.update(opacity=.28)

        deadline = ''
        if rev.project_deadline:
            deadline = 'Project deadline: ' + rev.project_deadline + '.'

        page = doc.new_page(width=595, height=842)
        page.insert_htmlbox(
            fitz.Rect(40, 40, 555, 320),
            f'<h1>{_escape(member.name)} — assigned passages</h1>'
            f'<p>Published revision {revision_number}. {deadline} Original pages '
            f'1–{len(source.pages)} are retained in full.</p>'
            '<p>Colored highlights identify this member’s assigned source passages. '
            'Annotation titles identify the member and task without relying on color.</p>'
            '<p>Shared rules still apply to everyone. They are listed separately in the '
            'published brief and are not highlighted as this member’s assigned work.</p>'
            '<p>Generated task labels are planning aids. The original instructions '
            'remain authoritative.</p>',
            css='* {font-family:sans-serif;font-size:12pt} h1 {font-size:22pt}')

        return doc.tobytes(garbage=4, deflate=True)
