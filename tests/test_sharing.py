import pymupdf as fitz
import pytest

from backend.models import Revision, Source
from backend.pdf import member_pdf, extract
from backend.layout import source_layout

from tests.fixtures import assignment_pdf, manual_revision, geometry_pdf


@pytest.mark.parametrize('rotation,crop',[(0,False),(90,False),(0,True)])
def test_member_pdf_geometry_and_immutable_original(tmp_path,rotation,crop):
    data=geometry_pdf(rotation,crop)
    src=extract(data)
    rev=manual_revision(src)
    path=tmp_path/'source.pdf'
    path.write_bytes(data)
    member=rev.members[0]
    pdf=member_pdf(path,src,rev,7,member.id)
    assert path.read_bytes()==data
    with fitz.open(stream=pdf,filetype='pdf') as doc:
        assert len(doc)==len(src.pages)+1
        for page in doc:
            for a in page.annots() or []:assert a.info['title']==member.name
    assert len(pdf)>0

def test_geometric_order_and_table_rows_do_not_mutate_source():
    doc=fitz.open()
    p=doc.new_page()
    p.insert_text((40,200),'Last paragraph')
    p.insert_text((40,60),'First paragraph')
    p.insert_text((40,100),'Method')
    p.insert_text((250,100),'Accuracy')
    src=extract(doc.tobytes())
    before=src.model_dump()
    layout=source_layout(src)
    assert layout['passage_order'][0]==src.passages[1].id
    assert layout['rows'][0]['passage_ids']==[src.passages[2].id,src.passages[3].id]
    assert src.model_dump()==before

def test_highlight_vertices_and_original_pages_are_preserved(tmp_path):
    from backend.pdf import range_quad,assigned_ranges
    data=geometry_pdf(90,True)
    source=extract(data)
    rev=manual_revision(source)
    path=tmp_path/'original.pdf'
    path.write_bytes(data)
    member=rev.members[0]
    out=member_pdf(path,source,rev,1,member.id)
    expected={}
    for r in rev.requirements:
        if r.owner==member.id:
            for ref in assigned_ranges(rev,r):
                p=next(p for p in source.passages if p.id==ref.passage_id)
                q=range_quad(source,ref)
                expected.setdefault(p.page,[]).append([(v.x,v.y) for v in q])
    with fitz.open(stream=out,filetype='pdf') as doc,fitz.open(stream=data,filetype='pdf') as original:
        for n in range(len(original)):
            assert doc[n].rotation==original[n].rotation
            assert doc[n].cropbox==original[n].cropbox
            assert doc[n].get_text()==original[n].get_text()
            page=doc[n]
            annots=list(page.annots() or [])
            assert len(annots)==len(expected.get(n+1,[]))
            for annot,quad in zip(annots,expected.get(n+1,[])):
                for got,want in zip(annot.vertices,quad):assert got==pytest.approx(want,abs=.001)
