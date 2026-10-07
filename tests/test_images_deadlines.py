"""Image evidence and project-date behavior across the real upload/export boundary."""
import io
import json
import zipfile
import pytest
import pymupdf as fitz
from fastapi.testclient import TestClient
from backend.app import create_app
from backend.models import Source, Revision, SourceRange
from backend.pdf import extract, prepare_upload, range_quad, export_zip, PDFError
from backend.source_context import visual_pages
from tests.fixtures import assignment_pdf, manual_revision
from tests.test_app import edit, approved


def scan_bytes(rotation=0):
    with fitz.open(stream=assignment_pdf(),filetype='pdf') as original,fitz.open() as scan:
        image=original[0].get_pixmap(matrix=fitz.Matrix(2,2)).tobytes('png')
        p=scan.new_page(width=595,height=842)
        p.insert_image(p.rect,stream=image)
        p.set_rotation(rotation)
        return scan.tobytes(),image


@pytest.mark.parametrize('rotation',[0,90,180,270])
def test_scan_recognition_and_highlights_retain_original_geometry(tmp_path,rotation):
    data,_=scan_bytes(rotation)
    source=extract(data)
    recognized=[p for p in source.passages if p.source_kind=='ocr']
    assert any('1. Design' in p.text for p in recognized)
    repeated=[p for p in recognized if 'Use the supplied dataset.' in p.text]
    assert len(repeated)==2
    assert repeated[0].bbox[1]+20<repeated[1].bbox[1]
    for p in recognized:
        q=range_quad(source,SourceRange(passage_id=p.id,start=0,end=len(p.text)))
        assert q.rect.height == pytest.approx(fitz.Rect(p.bbox).height,abs=.01)
        assert tuple(q.rect) == pytest.approx(tuple(p.bbox),abs=.01)
        display=fitz.Rect(p.display_bbox)
        assert display in fitz.Rect(0,0,source.pages[0].width,source.pages[0].height)
    path=tmp_path/'original.pdf'
    path.write_bytes(data)
    assert [p['page'] for p in visual_pages(source,path)]==[1]
    rev=manual_revision(source)
    rev.project_deadline='2026-12-10'
    z=zipfile.ZipFile(io.BytesIO(export_zip(path,source,rev,3)))
    manifest=json.loads(z.read('source-manifest.json'))
    refs=[r for task in manifest['requirements'] for r in task['refs']]
    assert all('text' not in r for r in refs)
    assert any('recognized_text' in r for r in refs)
    assert any('region_label' in r for r in refs)
    with fitz.open(stream=z.read('highlighted-assignment.pdf'),filetype='pdf') as doc:
        page=doc[0]
        for a,p in zip(page.annots(),source.passages):
            q=range_quad(source,SourceRange(passage_id=p.id,start=0,end=len(p.text)))
            for got,want in zip(a.vertices,q):assert got==pytest.approx(tuple(want),abs=.001)
    with fitz.open(stream=z.read('brief-m1.pdf'),filetype='pdf') as brief:
        assert 'Project deadline: 2026-12-10' in brief[0].get_text()
        assert all(p.get_images() for p in brief)
    assert path.read_bytes()==data


@pytest.mark.parametrize('image_format',['png','jpeg'])
def test_image_upload_keeps_raw_input_and_native_pdf_stays_unchanged(tmp_path,image_format):
    _,image=scan_bytes()
    if image_format=='jpeg':image=fitz.Pixmap(image).tobytes('jpeg')
    data,kind=prepare_upload(image)
    assert kind=='image' and data.startswith(b'%PDF')
    with TestClient(create_app(tmp_path,auth_required=False)) as c:
        r=c.post('/api/projects',files={'file':('assignment.png',image,'image/png')})
        assert r.status_code==201,r.text
        p=r.json()
        base='/api/projects/'+p['id']
        assert p['source']['upload_kind']=='image'
        assert c.get(base+'/uploaded-image').content==image
        assert c.get(base+'/source.pdf').content.startswith(b'%PDF')
        assert any(p['source_kind']=='ocr' for p in p['source']['passages'])
        assert c.post('/api/projects',files={'file':('bad.jpg',b'not an image')}).status_code==422
    native=assignment_pdf()
    assert prepare_upload(native)==(native,'pdf')


def test_failed_ocr_retains_visual_evidence_and_explicit_warning(monkeypatch,tmp_path):
    data,_=scan_bytes()
    def unavailable(*a,**kw):raise RuntimeError('OCR unavailable')
    monkeypatch.setattr(fitz.Page,'get_textpage_ocr',unavailable)
    source=extract(data)
    assert all(p.source_kind=='visual' for p in source.passages)
    assert any('recognition was unavailable' in w for w in source.warnings)
    path=tmp_path/'original.pdf'
    path.write_bytes(data)
    assert visual_pages(source,path)


def test_partial_ocr_preserves_native_text_and_adds_image_evidence():
    _,image=scan_bytes()
    with fitz.open() as doc:
        p=doc.new_page()
        p.insert_text((40,30),'Native shared rule: submit one report.')
        p.insert_image(fitz.Rect(40,60,550,780),stream=image)
        source=extract(doc.tobytes())
    assert any(p.source_kind=='text' and p.text=='Native shared rule: submit one report.' for p in source.passages)
    assert any(p.source_kind=='ocr' and 'Design' in p.text for p in source.passages)
    assert any(p.source_kind=='visual' for p in source.passages)


def test_native_formula_layout_is_preserved_and_sent_for_visual_review(tmp_path):
    from tests.fixtures import geometry_pdf
    from backend.layout import source_layout
    data=geometry_pdf()
    source=extract(data)
    layout=source_layout(source)
    formula={p.id for p in source.passages if p.text in ('E = mc','2')}
    assert formula <= set(layout['formatted_passage_ids'])
    assert any(f['kind']=='formula' for f in layout['findings'])
    path=tmp_path/'formula.pdf'
    path.write_bytes(data)
    assert 1 in [p['page'] for p in visual_pages(source,path)]


def test_ocr_excerpt_keeps_ink_beyond_approximate_character_boxes(tmp_path):
    from backend.pdf import region_group_image
    from tests.fixtures import self_contained_assignment_pdf
    with fitz.open(stream=self_contained_assignment_pdf(),filetype='pdf') as original,fitz.open() as scan:
        p=scan.new_page()
        p.insert_image(p.rect,stream=original[0].get_pixmap(matrix=fitz.Matrix(2,2)).tobytes('png'))
        source=extract(scan.tobytes())
        text=next(p for p in source.passages if p.text.startswith('Either'))
        ref=SourceRange(passage_id=text.id,start=0,end=len(text.text))
        image,clip=region_group_image(scan,source,[ref])
        assert clip.x1>=text.bbox[2]+3
        assert len(image)>100


def test_deadline_validation_and_immutable_publication(tmp_path):
    with TestClient(create_app(tmp_path,auth_required=False)) as c:
        p=c.post('/api/projects',files={'file':('test.pdf',assignment_pdf())}).json()
        p=approved(c,p)
        base='/api/projects/'+p['id']
        rev=p['revision']
        rev['project_deadline']='2026-11-20'
        p=edit(c,p,rev).json()
        assert p['approved_revision'] is None
        assert c.post(base+'/publish',json={'expected_revision':p['current_revision']}).status_code==409
        assert c.post(base+'/approve',json={'expected_revision':p['current_revision']}).status_code==200
        token=c.post(base+'/publish',json={'expected_revision':p['current_revision']}).json()['url'].split('/')[-1]
        public='/api/shared/'+token
        assert c.get(public).json()['project_deadline']=='2026-11-20'
        p['revision']['project_deadline']='2026-12-01'
        p=edit(c,p,p['revision']).json()
        assert p['approved_revision'] is None
        assert c.get(public).json()['project_deadline']=='2026-11-20'
        invalid=p['revision'].copy()
        invalid['project_deadline']='2026-02-30'
        assert edit(c,p,invalid).status_code==422
        p['revision']['project_deadline']=None
        p=edit(c,p,p['revision']).json()
        assert p['revision']['project_deadline'] is None
        pid=p['id']
    with TestClient(create_app(tmp_path,auth_required=False)) as c:
        assert c.get('/api/projects/'+pid).json()['revision']['project_deadline'] is None
        assert c.get(public).json()['project_deadline']=='2026-11-20'
