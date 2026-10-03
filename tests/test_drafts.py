import asyncio
import io
import json
import time
import threading
import zipfile
import pymupdf as fitz
import pytest
from fastapi.testclient import TestClient
from backend.app import create_app as secured_create_app
from functools import partial
create_app = partial(secured_create_app, auth_required=False)
from backend.drafts import Draft, Repair, Audit, payload, resolve
from backend.models import Source, Revision
from backend.store import Store
from backend.pdf import export_zip
from .fixtures import FixtureProvider, manual_revision


def wait(c,url):
    for _ in range(200):
        p=c.get(url).json()
        if p['jobs'][0]['status']!='running':return p
        time.sleep(.01)
    raise AssertionError('Job never finished')


def upload(c,data):
    p=c.post('/api/projects',files={'file':('test.pdf',data)}).json()
    return p,'/api/projects/'+p['id']


def start(c,url,revision=1,**kwargs):
    r=c.post(url+'/analysis',json={'expected_revision':revision,**kwargs})
    assert r.status_code==202,r.text
    return r.json()['job_id']


def test_two_stage_audit_is_read_only_and_revision_bound(tmp_path,data):
    provider=FixtureProvider()
    with TestClient(create_app(tmp_path,lambda:provider)) as c:
        p,url=upload(c,data)
        start(c,url)
        p=wait(c,url)
        assert p['current_revision']==2
        assert provider.calls==['Plan','PlanPatch']
        assert p['revision']['format_version']==3
        rev=p['revision']
        rev['extraction_acknowledged']=True
        p=c.put(url+'/revision',json={'expected_revision':2,'revision':rev}).json()
        assert c.post(url+'/approve',json={'expected_revision':3}).status_code==200
        start(c,url,3,operation='audit')
        p=wait(c,url)
        assert p['current_revision']==p['approved_revision']==3
        details=json.loads(p['jobs'][0]['details'])
        assert details['base_revision']==3 and details['audit']
        p=c.put(url+'/revision',json={'expected_revision':3,'revision':p['revision']}).json()
        assert p['current_revision']==4 and json.loads(p['jobs'][0]['details'])['base_revision']==3


def test_checkpoint_targeted_repair_survives_restart_and_rejects_stale(tmp_path,data):
    provider=FixtureProvider('invalid')
    with TestClient(create_app(tmp_path,lambda:provider)) as c:
        p,url=upload(c,data)
        start(c,url)
        p=wait(c,url)
        assert p['current_revision']==1 and p['jobs'][0]['status']=='failed'
        details=json.loads(p['jobs'][0]['details'])
        cid=details['checkpoint_id']
        assert details['validation_errors'] and provider.calls==['Plan','PlanPatch','PlanPatch']
        cp=c.get(url+'/checkpoints/'+cid).json()
        untouched=cp['data']['plan']['packages']
    provider.defect='repair'
    with TestClient(create_app(tmp_path,lambda:provider)) as c:
        start(c,url,operation='repair',checkpoint_id=cid)
        p=wait(c,url)
        assert p['current_revision']==2 and p['jobs'][0]['status']=='completed'
        cp2=c.get(url+'/checkpoints/'+json.loads(p['jobs'][0]['details'])['checkpoint_id']).json()
        assert cp2['data']['plan']['packages']==untouched
        assert provider.calls==['Plan','PlanPatch','PlanPatch','PlanPatch']
        assert c.post(url+'/analysis',json={'expected_revision':2,'operation':'repair','checkpoint_id':cid}).status_code==409


@pytest.mark.parametrize('defect',['missing','duplicate','unknown','owner','deliverable'])
def test_local_validation_detects_invalid_drafts(source,defect):
    base=manual_revision(source)
    draft=FixtureProvider().parse(Draft,'',payload(source,base))
    if defect=='missing':draft.packages.pop()
    if defect=='duplicate':draft.packages.append(draft.packages[0].model_copy())
    if defect=='unknown':draft.packages[0].passage_ids=['unknown']
    if defect=='owner':next(p for p in draft.packages if p.owner).owner='unknown'
    if defect=='deliverable':next(p for p in draft.packages if p.owner).deliverables[0].passage_ids=['unknown']
    _,errors=resolve(draft,source,base)
    assert errors


def test_cancellation_interrupts_async_provider_and_preserves_revision(tmp_path,data):
    entered=threading.Event()
    cancelled=threading.Event()
    class Slow:
        async def parse(self,*args):
            entered.set()
            try:await asyncio.sleep(30)
            except asyncio.CancelledError:
                cancelled.set()
                raise
    with TestClient(create_app(tmp_path,Slow)) as c:
        p,url=upload(c,data)
        jid=start(c,url)
        assert entered.wait(2)
        r=c.post(url+'/jobs/'+jid+'/cancel')
        assert r.status_code==200 and cancelled.wait(2)
        p=wait(c,url)
        assert p['current_revision']==1 and p['jobs'][0]['status']=='cancelled'
        assert c.post(url+'/jobs/'+jid+'/cancel').status_code==200


def test_overall_deadline_cancels_request(tmp_path,data):
    class Slow:
        async def parse(self,*args):await asyncio.sleep(10)
    with TestClient(create_app(tmp_path,Slow,operation_timeout=.04)) as c:
        p,url=upload(c,data)
        start(c,url)
        p=wait(c,url)
        assert p['current_revision']==1
        assert 'deadline' in p['jobs'][0]['error']
        assert json.loads(p['jobs'][0]['details'])['elapsed_seconds']<1


def test_cancelled_job_cannot_commit_even_if_response_arrives(tmp_path,data):
    with TestClient(create_app(tmp_path)) as c:
        p,url=upload(c,data)
        store=c.app.state.store
        jid=store.new_job(p['id'],1)
        store.cancel_job(p['id'],jid)
        assert not store.finish_job(p['id'],jid,1,'completed','Done',{},revision=Revision.model_validate(p['revision']))
        assert c.get(url).json()['current_revision']==1
        jid=store.new_job(p['id'],1)
        assert store.finish_job(p['id'],jid,1,'completed','Done',{},revision=Revision.model_validate(p['revision']))
        assert not store.cancel_job(p['id'],jid)
        assert c.get(url).json()['current_revision']==2


def test_compact_payload_and_source_only_brief(tmp_path,source,data):
    base=manual_revision(source)
    inputs=payload(source,base)
    assert all(set(p)=={'id','page','text','unreliable'} for p in inputs['passages'])
    draft=FixtureProvider().parse(Draft,'',inputs)
    rev,errors=resolve(draft,source,base)
    assert not errors
    item=next(r for r in rev.requirements if r.owner=='m1')
    item.description='A long readable task description. '*70
    original=tmp_path/'original.pdf'
    original.write_bytes(data)
    archive=zipfile.ZipFile(io.BytesIO(export_zip(original,source,rev,2)))
    doc=fitz.open(stream=archive.read('brief-m1.pdf'),filetype='pdf')
    text=''.join(p.get_text() for p in doc)
    assert 'Draft descriptions' not in text and 'A long readable task description.' not in text
    assert 'Assigned source passages' in text and 'Source page' in text
    assert 'Source page' in text
    manifest=json.loads(archive.read('source-manifest.json'))
    assert manifest['format_version']==2
    assert any(r['deliverables'] for r in manifest['requirements'])
    assert all(page.get_images() for page in doc)


def test_incomplete_package_can_be_saved_but_not_approved(source):
    from backend.validation import validate
    base=manual_revision(source)
    rev,errors=resolve(FixtureProvider().parse(Draft,'',payload(source,base)),source,base)
    assert not errors
    next(r for r in rev.requirements if r.owner).deliverables=[]
    assert validate(rev,source)==[]
    assert any('source-linked deliverables' in e for e in validate(rev,source,final=True))


def test_stream_progress_persists_without_applying_partial_revision(tmp_path,data):
    entered=threading.Event()
    release=threading.Event()
    class Streaming:
        async def parse(self,schema,instruction,payload,on_progress=None):
            on_progress('Receiving Gemini response',{'received_characters':128,'first_text_seconds':.2,'transport':'native_stream'})
            entered.set()
            while not release.is_set():await asyncio.sleep(.01)
            return FixtureProvider().parse(schema,instruction,payload)
    with TestClient(create_app(tmp_path,Streaming)) as c:
        p,url=upload(c,data)
        start(c,url,provider='gemini')
        try:
            assert entered.wait(2)
            partial=c.get(url).json()
            assert partial['current_revision']==1
            assert partial['jobs'][0]['stage']=='Receiving Gemini response'
            detail=json.loads(partial['jobs'][0]['details'])
            assert detail['stream']['received_characters']==128
            assert detail['provider']['transport']=='native_stream'
        finally:release.set()
        completed=wait(c,url)
        assert completed['current_revision']==2 and completed['approved_revision'] is None
        assert json.loads(completed['jobs'][0]['details'])['stream']['first_text_seconds']==.2
