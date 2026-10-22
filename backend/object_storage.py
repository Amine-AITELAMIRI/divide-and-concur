"""Private Supabase Storage. Credentials and signed URLs never reach browsers."""
import os
import re
from pathlib import Path
from urllib.parse import quote
import httpx


class ObjectStorage:
    def __init__(self, url, key, bucket='assignments', client=None):
        if not url.startswith('https://') or not key:
            raise ValueError('Cloud storage requires an HTTPS Supabase URL and a backend secret key.')
        self.url = url.rstrip('/') + '/storage/v1'
        self.bucket = bucket
        self.client = client or httpx.Client(timeout=60, follow_redirects=False)
        self.headers = {'apikey': key, 'Authorization': 'Bearer ' + key}

    def _request(self, method, path, **kwargs):
        try:
            response = self.client.request(method, self.url + path, headers=self.headers, **kwargs)
        except httpx.HTTPError:
            raise RuntimeError('Private file storage is unavailable. Please retry.') from None
        if response.is_error:
            # Do not expose SDK responses/headers/URLs containing credentials.
            raise RuntimeError(f'Private file storage request failed ({response.status_code}).')
        return response

    def path(self, pid, name):
        if not re.fullmatch(r'[0-9a-f]{32}', pid) or not re.fullmatch(r'[a-zA-Z0-9_.-]+', name):
            raise ValueError('Invalid file reference.')
        return '/object/' + quote(self.bucket, safe='') + '/' + pid + '/' + name

    def put(self, pid, name, data):
        self._request('POST', self.path(pid, name), content=data)

    def get(self, pid, name):
        return self._request('GET', self.path(pid, name)).content

    def delete_project(self, pid):
        # Always delete the first page: deletion shifts subsequent offsets.
        if not re.fullmatch(r'[0-9a-f]{32}', pid):
            raise ValueError('Invalid project reference.')
        while True:
            objects = self._request('POST', '/object/list/' + quote(self.bucket, safe=''),
                                    json={'prefix': pid, 'limit': 100, 'offset': 0}).json()
            names = [item['name'] for item in objects]
            if not names:
                return
            self._request('DELETE', '/object/' + quote(self.bucket, safe=''),
                          json={'prefixes': [pid + '/' + name for name in names]})


def from_environment():
    url = os.environ.get('SUPABASE_URL', '')
    key = os.environ.get('SUPABASE_SECRET_KEY', '')
    if bool(url) != bool(key):
        raise ValueError('Both Supabase storage settings must be configured.')
    return ObjectStorage(url, key, os.environ.get('SUPABASE_STORAGE_BUCKET', 'assignments')) if url else None
