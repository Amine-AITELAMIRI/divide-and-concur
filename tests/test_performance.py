import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import httpx
from fastapi.testclient import TestClient

from backend.app import create_app
from tests.test_capabilities import upload, publish


def test_preview_reuse_and_cache_never_bypass_access(tmp_path, monkeypatch):
    from backend import pdf
    original = pdf.preview
    renders = []

    def render(path, number):
        renders.append(number)
        return original(path, number)

    monkeypatch.setattr(pdf, 'preview', render)
    app = create_app(tmp_path)
    with TestClient(app) as client:
        project = upload(client)
        pid = project['id']
        base = '/api/projects/' + pid
        url = base + '/pages/1.png'
        with ThreadPoolExecutor(4) as pool:
            images = list(pool.map(lambda _: app.state.store.page_preview(pid, 1), range(4)))
        assert len(set(images)) == 1
        assert renders == [1]
        response = client.get(url)
        assert response.content == images[0]
        headers = {'If-None-Match': response.headers['etag']}
        cached = client.get(url, headers=headers)
        assert cached.status_code == 304 and cached.content == b''
        assert cached.headers['cache-control'] == 'private, no-cache, must-revalidate'
        assert client.get(base + '/pages/0.png').status_code == 404
        assert client.get(base + '/pages/999.png').status_code == 404

        token, _ = publish(client, project)
        shared = '/api/shared/' + token
        sid = client.get(shared).json()['snapshot_id']
        shared_image = shared + f'/snapshots/{sid}/pages/1.png'
        assert client.get(shared_image, headers=headers).status_code == 304
        assert renders.count(1) == 1
        assert client.post(base + '/revoke-share').status_code == 200
        assert client.get(shared_image, headers=headers).status_code == 404
        cookie = client.cookies
        client.cookies = httpx.Cookies()
        assert client.get(url, headers=headers).status_code == 401
        client.cookies = cookie
        with app.state.store.connect() as conn:
            conn.execute('UPDATE projects SET expires_at=? WHERE id=?', (
                (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(), pid))
        assert client.get(url, headers=headers).status_code == 410
        assert not (tmp_path / pid).exists()


def test_slow_access_check_does_not_block_health(tmp_path, monkeypatch):
    app = create_app(tmp_path)
    with TestClient(app) as client:
        project = upload(client)
    entered, release = threading.Event(), threading.Event()

    def slow_check(*args):
        entered.set()
        assert release.wait(3)
        return False

    monkeypatch.setattr(app.state.access, 'authorized', slow_check)

    async def probe():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url='http://testserver') as client:
            pending = asyncio.create_task(client.get('/api/projects/' + project['id']))
            try:
                assert await asyncio.to_thread(entered.wait, 1)
                health = await asyncio.wait_for(client.get('/api/health'), timeout=0.5)
                assert health.status_code == 200
            finally:
                release.set()
                assert (await pending).status_code == 401
    asyncio.run(probe())
