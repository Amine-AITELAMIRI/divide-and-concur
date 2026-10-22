import hashlib, json, time
import pytest
import pymupdf as fitz
from fastapi.testclient import TestClient
from backend.app import create_app
from backend.models import Source, Revision
from backend.pdf import member_pdf, extract
from backend.layout import source_layout
from tests.fixtures import assignment_pdf, manual_revision, geometry_pdf
from tests.test_app import approved, edit

@pytest.fixture
def secure(tmp_path):
    app=create_app(tmp_path)
    with TestClient(app) as c:
        yield c,app,tmp_path

def signin(c,root):
    pass  # Upload issues only this project's management cookie.

def publish(c):
    p=c.post('/api/projects',files={'file':('assignment.pdf',assignment_pdf())}).json()
    p=approved(c,p)
    base='/api/projects/'+p['id']
    r=c.post(base+'/publish',json={'expected_revision':p['current_revision']})
    assert r.status_code==200,r.text
    token=r.json()['url'].split('/')[-1]
    return p,token

@pytest.mark.parametrize('path',['/api/projects','/api/projects/missing/source.pdf','/api/projects/missing/pages/1.png'])
def test_private_routes_reject_anonymous(secure,path):
    c,_,_=secure
    assert c.get(path).status_code==401


def test_published_projection_isolation_update_consistency_revoke(secure):
    c,app,root=secure
    signin(c,root)
    p,token=publish(c)
    base='/api/projects/'+p['id']
    public='/api/shared/'+token
    first=c.get(public).json()
    sid=first['snapshot_id']
    version=public+'/snapshots/'+sid
    assert not {'jobs','history','notes','planning_issues'}&first.keys()
    old=json.dumps(first['requirements'])
    original=c.get(version+'/source.pdf').content
    rev=p['revision']
    rev['requirements'][0]['description']='PRIVATE DRAFT MUST NOT LEAK'
    p=edit(c,p,rev).json()
    assert 'PRIVATE DRAFT MUST NOT LEAK' not in c.get(public).text
    assert c.post(base+'/publish',json={'expected_revision':p['current_revision']}).status_code==409
    assert c.post(base+'/approve',json={'expected_revision':p['current_revision']}).status_code==200
    assert c.post(base+'/publish',json={'expected_revision':p['current_revision'],'note':'Updated for the team.'}).status_code==200
    newer=c.get(public).json()
    assert newer['snapshot_id']!=sid and newer['note']=='Updated for the team.'
    assert json.dumps(c.get(version).json()['requirements'])==old
    assert c.get(version+'/source.pdf').content==original
    member=first['members'][0]['id']
    pdf=c.get(version+'/members/'+member+'/highlighted.pdf')
    assert pdf.status_code==200
    with fitz.open(stream=pdf.content,filetype='pdf') as doc:
        assert len(doc)==len(first['source']['pages'])+1
        annotations=[a.info for page in doc for a in (page.annots() or [])]
        assert annotations and all(a['title']==first['members'][0]['name'] for a in annotations)
    # Share capability does not authorize any organizer endpoint or write.
    cookie=dict(c.cookies)
    c.cookies.clear()
    assert c.get(public).status_code==200
    assert c.get(base,headers={'Authorization':'Bearer '+token}).status_code==401
    assert c.put(base+'/revision',json={'expected_revision':p['current_revision'],'revision':rev}).status_code==401
    assert c.post(public,json={}).status_code==405
    assert c.get(version+'/pages/0.png').status_code==404
    assert c.get(version+'/members/unknown/highlighted.pdf').status_code==404
    c.cookies.update(cookie)
    assert c.post(base+'/revoke-share').status_code==200
    for suffix in ['', '/source.pdf','/pages/1.png','/members/'+member+'/highlighted.pdf']:
        assert c.get(version+suffix).status_code==404

def test_rotate_migration_and_no_draft_snapshot_access(secure):
    c,app,root=secure
    signin(c,root)
    p,token=publish(c)
    public='/api/shared/'+token
    sid=c.get(public).json()['snapshot_id']
    state=c.post('/api/projects/'+p['id']+'/rotate-share').json()
    new=state['url'].split('/')[-1]
    assert c.get(public).status_code==404
    assert c.get('/api/shared/'+new+'/snapshots/'+sid).status_code==404
    assert c.get('/api/shared/'+new+'/snapshots/'+str(p['current_revision']+1)).status_code==404
    with TestClient(create_app(root)) as fresh:
        assert fresh.get('/api/shared/'+new).json()['revision_number']==p['current_revision']
        assert fresh.get('/api/projects').status_code==401
    assert c.get('/api/projects/'+p['id']).json()['revision']==p['revision']


@pytest.mark.parametrize('rotation',[0,90,180,270])
@pytest.mark.parametrize('crop',[False,True])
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

def test_shared_rules_not_highlighted_as_personal_work(tmp_path):
    from backend.pdf import assigned_ranges
    data=assignment_pdf()
    source=extract(data)
    r=manual_revision(source)
    own=r.requirements[0]
    shared=r.requirements[1]
    shared.category='shared'
    shared.owner=None
    shared.effort=0
    own.refs.extend(shared.refs)
    assert not any(a.passage_id==b.passage_id for a in assigned_ranges(r,own) for b in shared.refs)

def test_publishing_has_one_atomic_revision_boundary(secure):
    from concurrent.futures import ThreadPoolExecutor
    c,app,root=secure
    signin(c,root)
    p,token=publish(c)
    store=app.state.store
    with ThreadPoolExecutor(2) as pool:
        edits=pool.submit(store.save,p['id'],p['current_revision'],Revision.model_validate(p['revision']))
        pub=c.post('/api/projects/'+p['id']+'/publish',json={'expected_revision':p['current_revision']})
        edits.result()
    assert pub.status_code in (200,409)
    public=c.get('/api/shared/'+token).json()
    assert public['revision_number']==p['current_revision']
    assert c.get('/api/projects/'+p['id']).json()['current_revision']==p['current_revision']+1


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
