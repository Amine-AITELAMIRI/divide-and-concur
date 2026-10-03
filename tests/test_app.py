import io
import zipfile
from concurrent.futures import ThreadPoolExecutor
import pytest
from fastapi.testclient import TestClient
from backend.app import create_app as secured_create_app
from functools import partial
create_app = partial(secured_create_app, auth_required=False)
from backend.store import Store, Conflict
from backend.models import Revision, Requirement, Source, SourceRange
from .fixtures import manual_revision, FixtureProvider


def edit(client,p,revision):
    return client.put(f"/api/projects/{p['id']}/revision",json={'expected_revision':p['current_revision'],'revision':revision})

def approved(client,p):
    p=edit(client,p,manual_revision(Source.model_validate(p['source'])).model_dump()).json()
    result=client.post(f"/api/projects/{p['id']}/approve",json={'expected_revision':p['current_revision']})
    assert result.status_code==200,result.text
    return result.json()


def test_upload_manual_review_approve_export_edit_invalidates(client,uploaded,data):
    p=uploaded
    pid=p['id']
    base=f'/api/projects/{pid}'
    assert client.get(base+'/source.pdf').content==data
    assert client.get(base+'/pages/1.png').content.startswith(b'\x89PNG')
    assert client.get(base+'/pages/0.png').status_code==404
    assert client.post(base+'/exports',json={'expected_revision':1}).status_code==409
    assert client.post(base+'/approve',json={'expected_revision':1}).status_code==422
    p=approved(client,p)
    result=client.post(base+'/exports',json={'expected_revision':p['current_revision']})
    assert result.status_code==200,result.text
    download=result.json()['url']
    z=zipfile.ZipFile(io.BytesIO(client.get(download).content))
    assert 'highlighted-assignment.pdf' in z.namelist()
    p=edit(client,p,p['revision']).json()
    assert p['approved_revision'] is None
    assert client.get(download).status_code==409
    assert client.post(base+'/exports',json={'expected_revision':p['current_revision']-1}).status_code==409


def test_persistence_and_interrupt_recovery(tmp_path,data):
    app=create_app(tmp_path)
    with TestClient(app) as c:
        p=c.post('/api/projects',files={'file':('test.pdf',data)}).json()
        p=approved(c,p)
        app.state.store.new_job(p['id'],p['current_revision'])
    with TestClient(create_app(tmp_path)) as c:
        result=c.get('/api/projects/'+p['id']).json()
        assert result['revision']==p['revision']
        assert result['approved_revision']==p['current_revision']
        assert result['jobs'][0]['status']=='interrupted'
        assert c.get('/api/projects').json()[0]['id']==p['id']


def test_conflict_concurrent_updates(client,uploaded):
    p=uploaded
    with ThreadPoolExecutor(2) as pool:
        responses=list(pool.map(lambda _:edit(client,p,p['revision']),range(2)))
    assert sorted(r.status_code for r in responses)==[200,409]


def test_stale_approval(client,uploaded):
    p=approved(client,uploaded)
    p2=edit(client,p,p['revision']).json()
    assert client.post(f"/api/projects/{p['id']}/approve",json={'expected_revision':p['current_revision']}).status_code==409
    assert client.get('/api/projects/'+p['id']).json()['approved_revision'] is None


def test_unclassified_upload_explains_next_step_without_warning_flood(client,uploaded):
    p=uploaded
    # Saving team names does not turn extraction placeholders into a proposal.
    p['revision']['members'][0]['name']='Amine'
    p['revision']['members'][1]['name']='Fouad'
    p=edit(client,p,p['revision']).json()
    base=f"/api/projects/{p['id']}"
    before=client.get(base).json()
    for acknowledge in (False,True):
        result=client.post(base+'/approve',json={'expected_revision':p['current_revision'],'acknowledge_imbalance':acknowledge})
        assert result.status_code==422
        assert result.json()['detail']=='No task allocation yet. Generate a proposal, or review and assign source passages manually, before approving.'
    after=client.get(base).json()
    assert after['revision']==before['revision']
    assert after['approved_revision'] is None and after['jobs']==[]


def test_split_merge_source_coverage_and_inseparable(client,uploaded):
    p=uploaded
    base=f"/api/projects/{p['id']}"
    r=p['revision']['requirements'][0]
    ref=r['refs'][0]
    passage=next(x for x in p['source']['passages'] if x['id']==ref['passage_id'])
    offset=passage['words'][1]['start']
    body={'expected_revision':1,'requirement_id':r['id'],'ref_index':0,'offset':offset,'confirm_independent':True}
    result=client.post(base+'/split',json=body)
    assert result.status_code==200,result.text
    p=result.json()
    a,b=p['revision']['requirements'][:2]
    assert a['refs'][0]['end']==b['refs'][0]['start']==offset
    assert a['needs_review'] and b['needs_review']
    assert not any('Unclassified' in x for x in p['validation'])
    result=client.post(base+'/merge',json={'expected_revision':p['current_revision'],'requirement_ids':[a['id'],b['id']]})
    assert result.status_code==200,result.text
    p=result.json()
    p['revision']['requirements'][0]['inseparable']=True
    p=edit(client,p,p['revision']).json()
    body['expected_revision']=p['current_revision']
    assert client.post(base+'/split',json=body).status_code==422


def test_member_shares_category_rules_and_invalid_evidence(client,uploaded):
    p=uploaded
    rev=p['revision']
    rev['members'][0]['target']=75
    assert edit(client,p,rev).status_code==422
    rev['members'][1]['target']=25
    rev['requirements'][0]['category']='shared'
    rev['requirements'][0]['owner']=rev['members'][0]['id']
    assert edit(client,p,rev).status_code==422
    rev['requirements'][0]['owner']=None
    rev['dependencies']=[{'source':rev['requirements'][0]['id'],'target':rev['requirements'][1]['id'],'kind':'stated','refs':[],'explanation':'Invented evidence'}]
    assert edit(client,p,rev).status_code==422


def test_missing_key_and_origin_protection(tmp_path,data,monkeypatch):
    monkeypatch.delenv('OPENAI_API_KEY',raising=False)
    with TestClient(create_app(tmp_path)) as c:
        p=c.post('/api/projects',files={'file':('a.pdf',data)}).json()
        r=c.post(f"/api/projects/{p['id']}/analysis",json={'expected_revision':1})
        assert r.status_code==422 and 'not configured' in r.text
        assert c.get('/api/status').json()['key_configured'] is False
        assert c.get('/api/status',headers={'Host':'evil.example'}).status_code==400
        assert c.post('/api/projects',headers={'Origin':'https://evil.example'},files={'file':('a.pdf',data)}).status_code==403
        assert c.get('/api/projects').status_code==200


def test_impossible_distribution_must_be_acknowledged(client,uploaded):
    p=uploaded
    s=Source.model_validate(p['source'])
    rev=manual_revision(s)
    first=rev.requirements[0]
    first.refs=[ref for r in rev.requirements for ref in r.refs]
    first.inseparable=True
    rev.requirements=[first]
    p=edit(client,p,rev.model_dump()).json()
    base=f"/api/projects/{p['id']}"
    assert p['metrics']['compromises']
    assert client.post(base+'/approve',json={'expected_revision':p['current_revision']}).status_code==422
    assert client.post(base+'/approve',json={'expected_revision':p['current_revision'],'acknowledge_imbalance':True}).status_code==200
