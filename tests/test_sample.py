from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from backend.app import create_app
from backend.sample import sample_project


def no_ai():
    raise AssertionError('The sample must not call an AI provider')


def test_sample_is_private_editable_publishable_and_isolated(tmp_path):
    app = create_app(tmp_path, provider_factory=no_ai)
    with TestClient(app) as owner, TestClient(app) as guest:
        response = owner.post('/api/samples/midnight-shuttle')
        assert response.status_code == 201, response.text
        p = response.json()
        base = '/api/projects/' + p['id']
        assert p['jobs'] == []
        assert p['validation'] == []
        assert p['approved_revision'] is None
        assert [m['name'] for m in p['revision']['members']] == ['Maya', 'Noah', 'Lina']
        assert len([r for r in p['revision']['requirements'] if r['category'] == 'assignable']) == 6
        assert datetime.fromisoformat(p['expires_at']) > datetime.now(timezone.utc) + timedelta(days=29)
        assert guest.get(base).status_code == 401
        assert owner.get(base + '/source.pdf').content == sample_project()[0]

        # Ordinary edits work; a fresh visitor's copy retains the template.
        revision = p['revision']
        revision['members'][0]['name'] = 'Taylor'
        moved = next(r for r in revision['requirements'] if r['category'] == 'assignable')
        moved['owner'] = revision['members'][0]['id']
        saved = owner.put(base + '/revision', json={'expected_revision': 1, 'revision': revision})
        assert saved.status_code == 200, saved.text
        assert owner.get(base).json()['revision']['members'][0]['name'] == 'Taylor'

        other = guest.post('/api/samples/midnight-shuttle').json()
        assert other['id'] != p['id'] and other['management_url'] != p['management_url']
        assert other['revision']['members'][0]['name'] == 'Maya'
        assert guest.get(base).status_code == 401
        other_base = '/api/projects/' + other['id']
        approved = guest.post(other_base + '/approve', json={'expected_revision': 1})
        assert approved.status_code == 200, approved.text
        published = guest.post(other_base + '/publish', json={'expected_revision': 1, 'note': ''})
        assert published.status_code == 200, published.text
        token = published.json()['url'].split('/')[-1]
        guest.cookies.clear()
        assert guest.get('/api/shared/' + token).status_code == 200
        assert guest.get(other_base).status_code == 401
        with app.state.store.connect() as conn:
            assert conn.execute('SELECT COUNT(*) FROM jobs').fetchone()[0] == 0


def test_sample_respects_upload_quota_and_cross_origin_protection(tmp_path, monkeypatch):
    monkeypatch.setenv('ORGANIZER_UPLOADS_PER_HOUR', '1')
    with TestClient(create_app(tmp_path, provider_factory=no_ai)) as client:
        assert client.post('/api/samples/midnight-shuttle', headers={'origin': 'https://evil.example'}).status_code == 403
        assert client.post('/api/samples/midnight-shuttle').status_code == 201
        assert client.post('/api/samples/midnight-shuttle').status_code == 429
