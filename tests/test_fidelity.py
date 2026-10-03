import io
import json
import zipfile
import hashlib
import pytest
import pymupdf as fitz
from backend.pdf import extract, exact_text, export_zip, range_quad, PDFError, region_image
from backend.models import SourceRange
from backend.validation import validate, metrics
from .fixtures import geometry_pdf, manual_revision

@pytest.mark.parametrize('rotation',[0,90,180,270])
@pytest.mark.parametrize('crop',[False,True])
def test_exact_occurrence_and_export_geometry(tmp_path,rotation,crop):
    data=geometry_pdf(rotation,crop)
    source=extract(data)
    path=tmp_path/'original.pdf'
    path.write_bytes(data)
    rev=manual_revision(source)
    repeated=[r for r in rev.requirements if exact_text(source,r.refs[0])=='REPEATED PHRASE']
    assert len(repeated)==2
    assert repeated[0].refs[0].passage_id != repeated[1].refs[0].passage_id
    assert range_quad(source,repeated[1].refs[0]).rect.y0 > range_quad(source,repeated[0].refs[0]).rect.y0+90
    assert validate(rev,source,final=True)==[]
    z=zipfile.ZipFile(io.BytesIO(export_zip(path,source,rev,7)))
    manifest=json.loads(z.read('source-manifest.json'))
    assert manifest['source_sha256']==hashlib.sha256(data).hexdigest()
    assert path.read_bytes()==data
    assert len(z.namelist())==4
    with fitz.open(stream=z.read('highlighted-assignment.pdf'),filetype='pdf') as pdf:
        assert len(pdf)==3
        assert pdf[0].rotation==rotation
        annotation_page=pdf[0]
        annots=list(annotation_page.annots())
        assert len(annots)==len([p for p in source.passages if p.page==1])
        for r,annot in zip(rev.requirements,annots):
            q=range_quad(source,r.refs[0])
            # Annotation vertices are source quads, independent of rotation/crop.
            for actual,expected in zip(annot.vertices,[q.ul,q.ur,q.ll,q.lr]):
                assert actual==pytest.approx(tuple(expected),abs=.001)
            assert annot.info['title']==next(m.name for m in rev.members if m.id==r.owner)
    with fitz.open(path) as pdf:
        for r in repeated:
            image,clip=region_image(pdf,source,r.refs[0])
            pix=fitz.Pixmap(image)
            assert pix.width>10 and pix.height>10
            # Ensure the clip actually contains dark source glyphs, not a wrong blank crop.
            assert min(pix.samples)<100


def test_multiline_multipage_and_shared_effort(tmp_path):
    data=geometry_pdf()
    s=extract(data)
    rev=manual_revision(s)
    p=tmp_path/'original.pdf'
    p.write_bytes(data)
    first=rev.requirements[2]
    first.refs+=rev.requirements[3].refs+rev.requirements[-1].refs
    removed={rev.requirements[3].id,rev.requirements[-1].id}
    rev.requirements=[r for r in rev.requirements if r.id not in removed]
    rev.requirements[0].category='shared'
    rev.requirements[0].owner=None
    rev.requirements[0].effort=1000
    before=metrics(rev)
    rev.requirements[0].effort=.1
    assert metrics(rev)==before
    assert validate(rev,s,final=True)==[]
    z=zipfile.ZipFile(io.BytesIO(export_zip(p,s,rev,2)))
    manifest=json.loads(z.read('source-manifest.json'))
    r=next(r for r in manifest['requirements'] if r['id']==first.id)
    assert [ref['page'] for ref in r['refs']]==[1,1,2]
    for m in rev.members:
        with fitz.open(stream=z.read(f'brief-{m.id}.pdf'),filetype='pdf') as brief:
            assert 'Shared instructions' in ''.join(p.get_text() for p in brief)
            assert all(p.get_images() for p in brief)
            assert 'rationale' not in ''.join(p.get_text() for p in brief)


def test_character_word_identity_and_normalized_separation(source,data):
    for p in source.passages:
        assert ''.join(c.text for c in p.chars)==p.text
        for w in p.words:
            assert p.text[w.start:w.end]==w.text
        assert len({c.id for c in p.chars})==len(p.chars)
    assert source.model_dump()==extract(data).model_dump()

@pytest.mark.parametrize('data,message',[(b'bad','valid PDF'),(b'%PDF-broken','damaged')])
def test_bad_pdf(data,message):
    with pytest.raises(PDFError,match=message):extract(data)


def test_encrypted_scanned_and_partial():
    doc=fitz.open()
    doc.new_page()
    with pytest.raises(PDFError,match='No readable'):extract(doc.tobytes())
    doc[0].insert_text((50,60),'Some text')
    encrypted=doc.tobytes(encryption=fitz.PDF_ENCRYPT_AES_256,owner_pw='owner',user_pw='secret')
    with pytest.raises(PDFError,match='Encrypted'):extract(encrypted)
    doc.new_page()
    s=extract(doc.tobytes())
    assert len(s.pages)==2 and any('No readable text' in w for w in s.warnings)


def test_invalid_range_coverage_unique_owner(source):
    rev=manual_revision(source)
    rev.requirements[0].refs[0].end=9999
    assert any('Invalid source range' in e for e in validate(rev,source))
    rev=manual_revision(source)
    rev.requirements.append(rev.requirements[0].model_copy(deep=True))
    assert any('overlaps' in e for e in validate(rev,source))
    rev=manual_revision(source)
    rev.requirements.pop()
    assert any('Unclassified' in e for e in validate(rev,source))


def test_region_excerpt_retains_formula_table_layout_and_masks_unselected_text(tmp_path):
    from backend.pdf import excerpt_groups,region_group_image
    data=geometry_pdf()
    s=extract(data)
    refs=[SourceRange(passage_id=p.id,start=0,end=len(p.text)) for p in s.passages if p.text in ('E = mc','2','Numbered list 1. Design','Column B: Test')]
    groups=excerpt_groups(s,refs)
    assert len(groups)==2
    assert len(groups[0][1])==2 and len(groups[1][1])==2
    with fitz.open(stream=data,filetype='pdf') as doc:
        image,clip=region_group_image(doc,s,groups[1][1])
        pix=fitz.Pixmap(image)
        # Both table columns stay on their original common baseline, 200+ pt apart.
        assert pix.width>540 and pix.height<40
        assert min(pix.samples)<50
        # Select first + third line, leaving middle line white in the preserved region.
        refs=[SourceRange(passage_id=s.passages[i].id,start=0,end=len(s.passages[i].text)) for i in (0,2)]
        image,clip=region_group_image(doc,s,refs)
        pix=fitz.Pixmap(image)
        y=int((212-clip.y0)*2)
        row=pix.samples[y*pix.stride:(y+1)*pix.stride]
        assert min(row)==255, 'unselected repeated occurrence must not leak into brief'
