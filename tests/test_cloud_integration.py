"""Opt-in test against a dedicated cloud project; uses synthetic files only."""
import os
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from backend.app import create_app
from backend.models import Revision
from backend.store import Conflict
from tests.fixtures import assignment_pdf, FixtureProvider

pytestmark=pytest.mark.skipif(os.environ.get('ORGANIZER_CLOUD_TEST')!='1',reason='Explicit dedicated cloud test configuration required')


def test_upload_generate_share_restart_expire(tmp_path):
    app=create_app(tmp_path,provider_factory=FixtureProvider)
    pid=None
    try:
        with TestClient(app) as c:
            data=assignment_pdf()
            response=c.post('/api/projects',files={'file':('cloud-test.pdf',data)})
            assert response.status_code==201,response.text
            p=response.json()
            pid=p['id']
            base='/api/projects/'+pid
            token=p['management_url'].split('/')[-1]
            result=c.post(base+'/analysis',json={'expected_revision':p['current_revision'],'provider':'openai'})
            assert result.status_code==202,result.text
            for _ in range(100):
                p=c.get(base).json()
                if p['jobs'][0]['status']!='running':break
                time.sleep(.1)
            assert p['jobs'][0]['status']=='completed',p['jobs'][0]
            assert c.post(base+'/approve',json={'expected_revision':p['current_revision']}).status_code==200
            public=c.post(base+'/publish',json={'expected_revision':p['current_revision']})
            assert public.status_code==200,public.text
            share='/api/shared/'+public.json()['url'].split('/')[-1]
            snapshot=c.get(share).json()
            sid=snapshot['snapshot_id']
            export=c.post(base+'/exports',json={'expected_revision':p['current_revision']})
            assert export.status_code==200,export.text
            export_url=export.json()['url']
            assert c.get(export_url).content.startswith(b'PK')
        # A completely empty filesystem must recover both source and export.
        shutil.rmtree(tmp_path/pid)
        fresh=create_app(tmp_path)
        with TestClient(fresh) as c:
            assert c.get(base).status_code==401
            assert c.get(share).json()['snapshot_id']==sid
            pdf_path=share+'/snapshots/'+sid+'/source.pdf'
            assert c.get(pdf_path).content==data
            assert c.post('/api/manage/open',json={'project_id':pid,'token':token}).status_code==200
            assert c.get(export_url).content.startswith(b'PK')
            # Concurrent updates preserve one revision boundary on PostgreSQL.
            def save(_):
                try:return fresh.state.store.save(pid,p['current_revision'],Revision.model_validate(p['revision']))
                except Conflict:return None
            with ThreadPoolExecutor(2) as pool:results=list(pool.map(save,range(2)))
            assert len([r for r in results if r])==1
            # Expiry denies access and deletes remote objects and database rows.
            with fresh.state.store.connect() as db:
                db.execute('UPDATE projects SET expires_at=? WHERE id=?',((datetime.now(timezone.utc)-timedelta(seconds=1)).isoformat(),pid))
            assert c.get(share).status_code==410
            assert c.get(pdf_path).status_code==404
            with pytest.raises(KeyError):fresh.state.store.get(pid)
    finally:
        if pid:app.state.store.purge(pid)
