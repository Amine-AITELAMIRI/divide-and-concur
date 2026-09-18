import pymupdf as fitz

from backend.models import SourceRange, Requirement, Revision, Member, COLORS


def assignment_pdf():
    """A small two-page assignment used by most of the tests."""
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((46, 60), "Research Methods | Team Assignment", fontsize=19)
    page.insert_text((46, 100), "Shared: Submit one PDF by November 10. Cite all external sources.", fontsize=11)
    page.insert_text((46, 140), "1. Literature summary", fontsize=13)
    page.insert_text((46, 165), "Summarize three papers on survey design.", fontsize=11)
    page.insert_text((46, 205), "2. Survey questions", fontsize=13)
    page.insert_text((46, 230), "Draft ten questions for a student survey.", fontsize=11)

    page = doc.new_page(width=595, height=842)
    page.insert_text((46, 60), "3. Results", fontsize=13)
    page.insert_text((46, 85), "Analyze the responses and write a short report.", fontsize=11)
    page.insert_text((46, 125), "Grading", fontsize=13)
    page.insert_text((46, 150), "Summary 40%, questions 30%, report 30%.", fontsize=11)
    return doc.tobytes()


def members():
    return [
        Member(id="m1", name="Amine", target=50, color=COLORS[0]),
        Member(id="m2", name="Fouad", target=50, color=COLORS[1]),
    ]


def manual_revision(source):
    # Alternate owners so a manual revision has a plausible split.
    reqs = []
    for i, p in enumerate(source.passages):
        owner = "m1" if i % 2 == 0 else "m2"
        reqs.append(Requirement(
            id=f"r{i}",
            refs=[SourceRange(passage_id=p.id, start=0, end=len(p.text))],
            category="assignable",
            owner=owner,
            needs_review=False,
        ))
    return Revision(members=members(), requirements=reqs, extraction_acknowledged=True)
