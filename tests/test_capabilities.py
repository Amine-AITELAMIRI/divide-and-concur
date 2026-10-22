import asyncio
import hashlib
import json

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.capabilities import COOKIE
from backend.models import Source
from tests.fixtures import assignment_pdf, manual_revision, FixtureProvider


def upload(client):
    response = client.post('/api/projects', files={'file': ('assignment.pdf', assignment_pdf())})
    assert response.status_code == 201, response.text
    return response.json()


def credentials(project):
    """The pair a management link encodes: project id plus bearer token."""
    return {'project_id': project['id'], 'token': project['management_url'].split('/')[-1]}


def publish(client, project):
    """Get a project to a published state and return (share token, export url)."""
    base = '/api/projects/' + project['id']
    source = Source.model_validate(project['source'])
    revision = manual_revision(source).model_dump()

    project = client.put(
        base + '/revision',
        json={'expected_revision': 1, 'revision': revision},
    ).json()

    assert client.post(base + '/approve', json={'expected_revision': 2}).status_code == 200
    link = client.post(base + '/publish', json={'expected_revision': 2}).json()['url']
    export = client.post(base + '/exports', json={'expected_revision': 2}).json()['url']
    return link.split('/')[-1], export


def test_no_accounts_project_isolation_and_fragment_management_links(tmp_path):
    app = create_app(tmp_path)
    with TestClient(app) as client:
        assert client.get('/api/status').status_code == 200

        # No project list, and the old login endpoint is gone for good.
        assert client.get('/api/projects').status_code == 401
        assert client.post('/api/auth/login', json={}).status_code == 404

        a = upload(client)
        a_cookie = client.cookies.get(COOKIE)
        # The token lives in the URL fragment, so it never reaches the server
        # in a request line or a referrer header.
        assert '#/manage/' in a['management_url']
        assert client.get('/api/projects/' + a['id']).json()['management_url'] is None

        # A second project in the same browser must not see the first one.
        client.cookies.clear()
        b = upload(client)
        assert client.get('/api/projects/' + a['id']).status_code == 401
        assert client.get('/api/projects/' + b['id']).status_code == 200

        # Opening a's link while b is the active cookie must not grant b.
        assert client.post('/api/manage/open', json={**credentials(a), 'project_id': b['id']}).status_code == 404

        client.cookies.clear()
        opened = client.post('/api/manage/open', json=credentials(a))
        assert opened.status_code == 200
        assert 'HttpOnly' in opened.headers['set-cookie']
        assert 'SameSite=strict' in opened.headers['set-cookie']
        assert client.get('/api/projects/' + a['id']).status_code == 200
        assert client.get('/api/projects/' + b['id']).status_code == 401

        # Only the hash is stored, never the token itself.
        with app.state.store.connect() as db:
            row = db.execute(
                'SELECT management_hash FROM projects WHERE id=?', (a['id'],)).fetchone()
            expected = hashlib.sha256(credentials(a)['token'].encode()).hexdigest()
            assert row[0] == expected
            assert row[0] != credentials(a)['token']

        assert not (tmp_path / 'organizer-setup-code').exists()

        # Cross-origin and cross-site writes are refused.
        assert client.post('/api/manage/open', json=credentials(a),
                           headers={'origin': 'https://evil.example'}).status_code == 403
        assert client.delete('/api/projects/' + a['id'],
                             headers={'sec-fetch-site': 'cross-site'}).status_code == 403

    # The token still works after a restart: it is in the database, not in
    # the process.
    with TestClient(create_app(tmp_path)) as client:
        assert client.post('/api/manage/open', json=credentials(a)).status_code == 200
        assert client.get('/api/projects/' + a['id']).status_code == 200


def test_readonly_public_link_delete_erases_all_artifacts(tmp_path):
    app = create_app(tmp_path)
    with TestClient(app) as client:
        project = upload(client)
        pid = project['id']
        base = '/api/projects/' + pid
        token, export = publish(client, project)

        public = '/api/shared/' + token
        snapshot = client.get(public).json()['snapshot_id']

        # The public link works without any cookie at all...
        client.cookies.clear()
        assert client.get(public).status_code == 200

        # ...but it grants nothing else.
        for endpoint in [base, base + '/source.pdf', base + '/pages/1.png', export]:
            assert client.get(endpoint).status_code == 401
        assert client.post('/api/manage/open', json={'project_id': pid, 'token': token}).status_code == 404
        assert client.post(base + '/extend').status_code == 401
        assert client.delete(base).status_code == 401

        # Deleting removes the files and every row, not just the project.
        client.post('/api/manage/open', json=credentials(project))
        assert client.delete(base).json() == {'deleted': True}
        assert not (tmp_path / pid).exists()
        assert client.post('/api/manage/open', json=credentials(project)).status_code == 404
        assert client.get(public).status_code == 404
        assert client.get(public + '/snapshots/' + snapshot + '/source.pdf').status_code == 404

        with app.state.store.connect() as db:
            for table in ('projects', 'revisions', 'jobs', 'checkpoints',
                          'exports', 'shares', 'publications'):
                count = db.execute('SELECT count(*) FROM ' + table).fetchone()[0]
                assert count == 0

        # Late writes against a deleted project must fail rather than
        # resurrect a half project.
        with pytest.raises(KeyError):
            app.state.store.checkpoint(pid, 'late', {}, [])
        with pytest.raises(KeyError):
            app.state.store.add_export(pid, 2, b'late')


@pytest.mark.parametrize('mode', ['public_request', 'cleanup', 'restart', 'management_open'])
def test_expiration_erases_data_and_cannot_be_extended_after_expiry(tmp_path, mode):
    app = create_app(tmp_path)
    with TestClient(app) as client:
        project = upload(client)
        pid = project['id']
        token, _ = publish(client, project)
        with app.state.store.connect() as db:
            db.execute(
                "UPDATE projects SET expires_at='2000-01-01T00:00:00+00:00' WHERE id=?", (pid,))

        if mode == 'public_request':
            assert client.get('/api/shared/' + token).status_code == 410
        elif mode == 'cleanup':
            client.portal.call(app.state.cleanup)
        elif mode == 'management_open':
            assert client.post('/api/manage/open', json=credentials(project)).status_code == 404

    # Whatever triggered it, the data is gone for good on the next start.
    with TestClient(create_app(tmp_path)) as client:
        assert not (tmp_path / pid).exists()
        assert client.get('/api/shared/' + token).status_code == 404
        assert client.post('/api/manage/open', json=credentials(project)).status_code == 404
        assert client.post('/api/projects/' + pid + '/extend').status_code == 401


def test_expiry_is_fixed_public_reads_do_not_extend_and_owner_can_renew(tmp_path):
    from datetime import datetime, timezone

    app = create_app(tmp_path)
    with TestClient(app) as client:
        project = upload(client)
        pid = project['id']
        token, _ = publish(client, project)

        remaining = datetime.fromisoformat(project['expires_at']) - datetime.now(timezone.utc)
        assert 29.99 < remaining.total_seconds() / 86400 <= 30

        # Public reads must not quietly renew the project, otherwise a link
        # that is shared once lives forever.
        public = client.get('/api/shared/' + token).json()
        assert public['expires_at'] == project['expires_at']

        old = project['expires_at']
        renewed = client.post('/api/projects/' + pid + '/extend')
        assert renewed.status_code == 200
        assert renewed.json()['expires_at'] > old
        assert client.get('/api/shared/' + token).json()['expires_at'] == renewed.json()['expires_at']


def test_delete_cancels_analysis_without_recreating_records(tmp_path):
    class Slow:
        cancelled = False

        async def parse(self, *args, **kwargs):
            try:
                await asyncio.sleep(20)
            except asyncio.CancelledError:
                self.cancelled = True
                raise

        async def close(self):
            pass

    provider = Slow()
    app = create_app(tmp_path, provider_factory=lambda: provider)
    with TestClient(app) as client:
        project = upload(client)
        base = '/api/projects/' + project['id']
        started = client.post(base + '/analysis', json={'expected_revision': 1})
        assert started.status_code == 202, started.text

        assert client.delete(base).status_code == 200
        # The job must actually stop, not finish writing into a deleted
        # project and recreate its rows.
        assert provider.cancelled

        with app.state.store.connect() as db:
            assert db.execute('SELECT count(*) FROM jobs').fetchone()[0] == 0
            assert db.execute('SELECT count(*) FROM revisions').fetchone()[0] == 0
        assert not (tmp_path / project['id']).exists()


def test_legacy_projects_are_private_and_get_local_recovery_links(tmp_path):
    from backend.store import Store
    from backend.pdf import extract

    store = Store(tmp_path)
    data = assignment_pdf()
    source = extract(data)
    pid = store.create('Legacy', data, source, manual_revision(source))

    with TestClient(create_app(tmp_path)) as client:
        # A project from before tokens existed is not public by default.
        assert client.get('/api/projects/' + pid).status_code == 401

        recovery = tmp_path / 'private-management-links.json'
        link = json.loads(recovery.read_text())[0]
        # The file holds bearer links, so it is readable by the owner only.
        assert recovery.stat().st_mode & 0o777 == 0o600

        token = link['url'].split('/')[-1]
        assert client.post('/api/manage/open', json={'project_id': pid, 'token': token}).status_code == 200

        client.delete('/api/projects/' + pid)
        assert json.loads(recovery.read_text()) == []


def test_anonymous_upload_rate_limit(tmp_path, monkeypatch):
    monkeypatch.setenv('ORGANIZER_UPLOADS_PER_HOUR', '1')
    with TestClient(create_app(tmp_path)) as client:
        upload(client)
        second = client.post('/api/projects', files={'file': ('assignment.pdf', assignment_pdf())})
        assert second.status_code == 429
