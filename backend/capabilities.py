"""Who is allowed to touch a project.

There are no accounts on purpose. Every project has one bearer token that the
organizer gets at upload time (in the URL fragment, so it never hits a server
log) and a hash of it stored in the database. A cookie scoped to that project
carries it afterwards. Nothing here grants access to any other project.
"""
import hashlib
import json
import os
import secrets
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from fastapi import HTTPException

COOKIE = 'project_management'
DAYS = 30


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def expiry():
    return (datetime.now(timezone.utc) + timedelta(days=DAYS)).isoformat()


class Capabilities:
    def __init__(self, store, enabled=True):
        self.store = store
        self.enabled = enabled
        # Rate limit buckets, only used when there is no Postgres behind us.
        self.requests = defaultdict(deque)
        self._migrate()
        self._rescue_legacy_projects()

    def _migrate(self):
        """Add the capability columns to databases created before they existed."""
        with self.store.connect() as conn:
            columns = self.store.columns(conn, 'projects')
            if 'expires_at' not in columns:
                conn.execute('ALTER TABLE projects ADD COLUMN expires_at TEXT')
            if 'management_hash' not in columns:
                conn.execute('ALTER TABLE projects ADD COLUMN management_hash TEXT')
            # Grace period: old projects are kept for 30 days after the upgrade
            # instead of disappearing on the first request.
            conn.execute('UPDATE projects SET expires_at=? WHERE expires_at IS NULL', (expiry(),))

        # The old login/session tables are dead weight now.
        with self.store.connect() as conn:
            for table in ('organizer', 'sessions', 'login_attempts'):
                conn.execute(f'DROP TABLE IF EXISTS {table}')
        (self.store.root / 'organizer-setup-code').unlink(missing_ok=True)

    def _rescue_legacy_projects(self):
        """Projects without a management hash get a private recovery link.

        They were created before tokens existed, so there is no way for the
        owner to prove they own them. I write the links to a 0600 file in the
        data directory rather than making the projects public.
        """
        recovery = self.store.root / 'private-management-links.json'
        links = []
        if recovery.exists():
            links = json.loads(recovery.read_text())

        with self.store.connect() as conn:
            rows = list(conn.execute(
                'SELECT id,name,expires_at FROM projects WHERE management_hash IS NULL'))

        for row in rows:
            token = self.issue(row['id'])
            links.append({
                'id': row['id'],
                'name': row['name'],
                'url': f"/#/manage/{row['id']}/{token}",
                'expires_at': row['expires_at'],
            })

        if rows:
            fd = os.open(recovery, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, 'w') as handle:
                json.dump(links, handle, indent=2)

    def issue(self, project_id):
        token = secrets.token_urlsafe(32)
        with self.store.connect() as conn:
            conn.execute(
                'UPDATE projects SET management_hash=?,expires_at=COALESCE(expires_at,?) WHERE id=?',
                (digest(token), expiry(), project_id))
        return token

    def authorized(self, request, project_id):
        if not self.enabled:
            return True
        token = request.cookies.get(COOKIE, '')
        return self.valid(project_id, token)

    def valid(self, project_id, token):
        # Cheap sanity check before touching the database.
        if not 20 <= len(token) <= 128:
            return False
        now = datetime.now(timezone.utc).isoformat()
        with self.store.connect() as conn:
            row = conn.execute(
                'SELECT 1 FROM projects WHERE id=? AND management_hash=? AND expires_at>?',
                (project_id, digest(token), now)).fetchone()
        return bool(row)

    def cookie(self, response, project_id, token):
        # Scoped to one project, so a second project in the same browser does
        # not silently inherit the first one's access.
        response.set_cookie(
            COOKIE,
            token,
            httponly=True,
            secure=os.environ.get('ORGANIZER_SECURE_COOKIES') == '1',
            samesite='strict',
            max_age=DAYS * 86400,
            path='/api/projects/' + project_id,
        )

    def limit(self, key, maximum, seconds=3600):
        """Simple counter. Postgres when hosted, in-memory deque locally."""
        if not self.enabled:
            return
        if self.store.database_url:
            self._limit_db(key, maximum, seconds)
            return
        self._limit_memory(key, maximum, seconds)

    def _limit_db(self, key, maximum, seconds):
        import uuid
        timestamp = datetime.now(timezone.utc)
        window_start = (timestamp - timedelta(seconds=seconds)).isoformat()
        day_ago = (timestamp - timedelta(days=1)).isoformat()
        with self.store.connect() as conn:
            # Take the write lock first so two workers cannot both slip under
            # the limit at the same moment.
            conn.execute('BEGIN IMMEDIATE')
            conn.execute('DELETE FROM rate_events WHERE created<?', (day_ago,))
            count = conn.execute(
                'SELECT COUNT(*) FROM rate_events WHERE bucket=? AND created>?',
                (key, window_start)).fetchone()[0]
            if count >= maximum:
                raise HTTPException(429, 'Usage limit reached. Please try again later.')
            conn.execute('INSERT INTO rate_events VALUES (?,?,?)',
                         (uuid.uuid4().hex, key, timestamp.isoformat()))

    def _limit_memory(self, key, maximum, seconds):
        now = time.monotonic()
        # Drop empty buckets now and then so a long-running process does not
        # keep one deque per visitor forever.
        if len(self.requests) > 10000:
            kept = {}
            for bucket, queue in self.requests.items():
                if queue and queue[-1] > now - 86400:
                    kept[bucket] = queue
            self.requests = defaultdict(deque, kept)

        queue = self.requests[key]
        while queue and queue[0] <= now - seconds:
            queue.popleft()
        if len(queue) >= maximum:
            raise HTTPException(429, 'Usage limit reached. Please try again later.')
        queue.append(now)
