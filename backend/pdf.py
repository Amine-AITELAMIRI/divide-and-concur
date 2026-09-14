"""The source coordinate system.

Everything that points at the document resolves through the character ranges
produced here: previews, highlights, annotations. There is one coordinate
space and it is unrotated, crop-relative, in PDF points.

A source range is (passage_id, start, end) where start/end index into
passage.text as Python string offsets, i.e. Unicode code points. Every
character also carries its quad, so a highlight follows the real glyph
orientation instead of a bounding box.
"""
import hashlib
import math
import re
import threading
from functools import wraps
from pathlib import Path

import pymupdf as fitz

from .models import Character, Word, Passage, Source, PageInfo, SourceRange

MAX_BYTES = 30 * 1024 * 1024
MAX_PAGES = 100
MAX_CHARS = 350_000

# PyMuPDF is not thread safe. The server handles uploads in worker threads,
# so every entry point that touches a document goes through this lock.
PDF_LOCK = threading.RLock()


def serialized_pdf(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        with PDF_LOCK:
            return fn(*args, **kwargs)
    return wrapped


class PDFError(ValueError):
    """Something about the document itself is wrong; the user can fix it."""


def points(quad):
    """Quad as JSON-friendly points, in the order UL, UR, LL, LR."""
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
                        bbox=list(bbox),
                        display_bbox=list(bbox * page.rotation_matrix),
                        chars=chars,
                        words=words,
                        unreliable=unreliable,
                    ))
                    count += len(chars)
                    total += len(chars)
                    if total > MAX_CHARS:
                        raise PDFError(
                            "PDF exceeds 350,000 extracted characters. Use a smaller "
                            "assignment; nothing was truncated.")

            if not count:
                pwarnings.append(
                    'No readable text found on this page; check whether it is intentionally '
                    'blank.')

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


def exact_text(source: Source, ref: SourceRange):
    p, _ = range_chars(source, ref)
    return p.text[ref.start:ref.end]


def range_quad(source: Source, ref: SourceRange):
    """One quad covering a range, oriented like the first real glyph."""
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


def rgb(color):
    return tuple(int(color[i:i + 2], 16) / 255 for i in (1, 3, 5))


@serialized_pdf
def preview(path: Path, page_number: int):
    with fitz.open(path) as doc:
        page = doc[page_number - 1]
        return page.get_pixmap(matrix=fitz.Matrix(1.5, 1.5), alpha=False).tobytes("png")
