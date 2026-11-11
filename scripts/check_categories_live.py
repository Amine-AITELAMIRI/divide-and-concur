"""Opt-in paid provider check: ORGANIZER_LIVE_CATEGORIES=1 uv run python -m scripts.check_categories_live.
Uses existing backend environment credentials, never fixture model responses.
"""
import io
import json
import os
import time
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient
from backend.app import create_app
from tests.category_fixtures import DOCUMENTS, category_pdf


def main():
    if os.environ.get('ORGANIZER_LIVE_CATEGORIES') != '1':
        raise SystemExit('Explicit opt-in required: ORGANIZER_LIVE_CATEGORIES=1')
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[1]/'.env.local', override=False)
    output = Path('output/category-live')
    output.mkdir(parents=True, exist_ok=True)
    with TestClient(create_app(output/'data')) as client:
        for category in DOCUMENTS:
            pdf = category_pdf(category)
            (output/f'{category}.pdf').write_bytes(pdf)
            response = client.post('/api/projects', files={'file': (f'{category}.pdf', pdf, 'application/pdf')})
            assert response.status_code == 201, response.text
            project = response.json(); url = '/api/projects/'+project['id']
            revision = project['revision']; revision['project_type'] = category
            for member, name in zip(revision['members'], ['Maya', 'Noah']): member['name'] = name
            saved = client.put(url+'/revision', json={'expected_revision': 1, 'revision': revision})
            assert saved.status_code == 200, saved.text
            start = time.monotonic()
            started = client.post(url+'/analysis', json={'expected_revision': 2})
            assert started.status_code == 202, started.text
            print(category, 'started', flush=True)
            while time.monotonic()-start < 900:
                project = client.get(url).json()
                if project['jobs'][0]['status'] not in ('running', 'queued'): break
                time.sleep(2)
            (output/f'{category}-result.json').write_text(json.dumps(project, indent=2))
            assert project['jobs'][0]['status'] == 'completed', project['jobs'][0]['error']
            assert not project['validation'], project['validation']
            assert not project['metrics']['unassigned']
            assert project['revision']['project_type'] == category
            assert all(r['effort'] == 0 for r in project['revision']['requirements'] if r['category'] == 'shared')
            current = project['current_revision']
            approved = client.post(url+'/approve', json={'expected_revision': current, 'acknowledge_imbalance': True})
            assert approved.status_code == 200, approved.text
            publication = client.post(url+'/publish', json={'expected_revision': current})
            assert publication.status_code == 200, publication.text
            token = publication.json()['url'].split('/')[-1]
            assert client.get('/api/shared/'+token).status_code == 200
            export = client.post(url+'/exports', json={'expected_revision': current})
            assert export.status_code == 200, export.text
            archive = client.get(export.json()['url']).content
            with zipfile.ZipFile(io.BytesIO(archive)) as files: assert len(files.namelist()) >= 3
            (output/f'{category}.zip').write_bytes(archive)
            print(category, 'passed upload/generation/approval/sharing/export in', round(time.monotonic()-start), 'seconds', flush=True)


if __name__ == '__main__': main()
