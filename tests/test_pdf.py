import pytest

from backend.pdf import extract, exact_text, range_quad, PDFError
from backend.models import SourceRange

from .fixtures import assignment_pdf


def test_extract_keeps_offsets_and_geometry():
    source = extract(assignment_pdf())

    assert source.sha256
    assert source.pages
    assert source.passages

    for passage in source.passages:
        # Every character has its own box, and the offsets index the text.
        assert len(passage.chars) == len(passage.text)
        assert passage.text == ''.join(c.text for c in passage.chars)


def test_exact_text_comes_from_the_passage_not_a_search():
    source = extract(assignment_pdf())
    passage = source.passages[0]

    ref = SourceRange(passage_id=passage.id, start=0, end=5)
    assert exact_text(source, ref) == passage.text[:5]

    # The quad covers real characters, so it has an area.
    quad = range_quad(source, ref)
    assert quad.rect.width > 0 and quad.rect.height > 0


def test_bad_ranges_are_rejected():
    source = extract(assignment_pdf())
    passage = source.passages[0]

    with pytest.raises(ValueError):
        exact_text(source, SourceRange(passage_id="nope", start=0, end=1))
    with pytest.raises(ValueError):
        exact_text(source, SourceRange(passage_id=passage.id, start=0, end=len(passage.text) + 5))


def test_not_a_pdf_is_rejected():
    with pytest.raises(PDFError):
        extract(b"hello")
