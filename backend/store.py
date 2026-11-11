"""Persistence: one SQLite file locally, PostgreSQL when hosted.

Every query goes through connect(), which is the only place that knows which
of the two backends it is talking to. Application SQL uses qmark parameters
so the same statement works on both.

The store also owns the files that go with a project (the original PDF, the
exported ZIPs) because deleting a project has to delete both halves or the
janitor ends up hunting orphans forever.
"""
import json
import os
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from functools import wraps
from pathlib import Path

from .models import Revision, Source


def now():
    return datetime.now(timezone.utc).isoformat()


class Conflict(ValueError):
    """The caller's view of the project is out of date."""


def filesystem_operation(fn):
    """Serialise writes that touch both the database and the filesystem."""
    @wraps(fn)
    def wrapped(self, *args, **kwargs):
        with self._filesystem_lock:
            return fn(self, *args, **kwargs)
    return wrapped


class Store:
    def __init__(self, root: Path):
        self._filesystem_lock = threading.RLock()
        self.root = root
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.db = root / "organizer.sqlite3"
        self.database_url = os.environ.get('ORGANIZER_DATABASE_URL')

        # Identifies this process in the job lease table, so a dead worker's
        # jobs can be reclaimed without touching a live one.
        self.worker_id = uuid.uuid4().hex

        from .object_storage import from_environment
        if self.database_url:
            self.objects = from_environment()
        else:
            self.objects = None

        if self.database_url and self.objects is None:
            raise ValueError('Hosted PostgreSQL requires durable private file storage.')

        self._pool = self._create_pool() if self.database_url else None

        with self.connect() as conn:
            if not self.database_url:
                conn.execute('PRAGMA journal_mode=WAL')
            conn.executescript('''
            CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, created TEXT NOT NULL,
                source TEXT NOT NULL, current INTEGER NOT NULL, approved INTEGER);
            CREATE TABLE IF NOT EXISTS revisions (
                project TEXT NOT NULL, number INTEGER NOT NULL, created TEXT NOT NULL,
                data TEXT NOT NULL, PRIMARY KEY(project,number));
            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, project TEXT NOT NULL, base INTEGER NOT NULL,
                status TEXT NOT NULL, stage TEXT NOT NULL, error TEXT,
                created TEXT NOT NULL, updated TEXT NOT NULL,
                details TEXT NOT NULL DEFAULT '{}');
            CREATE TABLE IF NOT EXISTS checkpoints (
                id TEXT PRIMARY KEY, project TEXT NOT NULL,
                fingerprint TEXT NOT NULL, data TEXT NOT NULL,
                errors TEXT NOT NULL, created TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS exports (
                id TEXT PRIMARY KEY, project TEXT NOT NULL,
                revision INTEGER NOT NULL, created TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS artifact_intents (
                project TEXT PRIMARY KEY, created TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS workers (
                id TEXT PRIMARY KEY, heartbeat TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS job_leases (
                job TEXT PRIMARY KEY, worker TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS rate_events (
                id TEXT PRIMARY KEY, bucket TEXT NOT NULL, created TEXT NOT NULL);
            ''')

            if self.database_url:
                conn.execute('INSERT INTO workers VALUES (?,?)', (self.worker_id, now()))
            else:
                # Local mode has one process, so anything still "running" at
                # startup died with the previous process.
                conn.execute(
                    "UPDATE jobs SET status='interrupted',stage='Retry available',"
                    "error='Server restarted during analysis. Your saved revision is intact.',"
                    "updated=? WHERE status='running'", (now(),))

    def heartbeat(self):
        """Hosted only: prove this worker is alive, reclaim dead workers' jobs."""
        if not self.database_url:
            return
        cutoff = (datetime.now(timezone.utc) - timedelta(minutes=3)).isoformat()
        with self.connect() as conn:
            conn.execute('UPDATE workers SET heartbeat=? WHERE id=?', (now(), self.worker_id))
            conn.execute(
                "UPDATE jobs SET status='interrupted',stage='Retry available',"
                "error='Server restarted during analysis. Your saved revision is intact.',"
                "updated=? WHERE status='running' AND id IN ("
                "SELECT l.job FROM job_leases l LEFT JOIN workers w ON l.worker=w.id "
                "WHERE w.heartbeat<? OR w.id IS NULL)",
                (now(), cutoff))
            conn.execute('DELETE FROM workers WHERE heartbeat<?', (cutoff,))

    def _create_pool(self):
        from psycopg_pool import ConnectionPool
        from .database import row_factory
        from urllib.parse import parse_qs, urlsplit

        sslmode = parse_qs(urlsplit(self.database_url).query).get('sslmode', [''])[0]
        if sslmode not in ('require', 'verify-ca', 'verify-full'):
            raise ValueError('Hosted database connections must require TLS.')
        return ConnectionPool(
            self.database_url, min_size=0, max_size=4, timeout=15,
            max_idle=300, max_lifetime=1800, open=True,
            kwargs={'connect_timeout': 15, 'prepare_threshold': None, 'row_factory': row_factory},
            check=ConnectionPool.check_connection,
        )

    def close(self):
        if self._pool:
            self._pool.close()

    @contextmanager
    def connect(self):
        if self.database_url:
            from .database import PostgresConnection
            # The pool commits/rolls back before returning each connection.
            # SET LOCAL cannot leak schema state between transactions.
            with self._pool.connection() as pg:
                pg.execute('SET LOCAL search_path TO organizer')
                yield PostgresConnection(pg)
            return

        conn = sqlite3.connect(self.db, timeout=20)
        conn.row_factory = sqlite3.Row
        # Overwrite deleted rows instead of leaving them in free pages. The
        # assignments are coursework, not just metadata.
        conn.execute("PRAGMA secure_delete=ON")
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def columns(self, conn, table):
        if self.database_url:
            return conn.columns(table)
        return {row['name'] for row in conn.execute(f'PRAGMA table_info({table})')}

    def table_exists(self, conn, table):
        if self.database_url:
            return conn.table_exists(table)
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
        return bool(row)

    def _write_file(self, pid, name, data):
        if self.objects:
            self.objects.put(pid, name, data)
        folder = self.root / pid
        folder.mkdir(exist_ok=True, mode=0o700)
        (folder / name).write_bytes(data)

    def put_file(self, pid, name, data):
        with self.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            if not conn.execute('SELECT 1 FROM projects WHERE id=?', (pid,)).fetchone():
                raise KeyError('Project not found.')
            self._write_file(pid, name, data)

    def file(self, pid, name):
        path = self.root / pid / name
        if not path.exists() and self.objects:
            data = self.objects.get(pid, name)
            path.parent.mkdir(exist_ok=True, mode=0o700)
            # Write then rename, so two simultaneous preview requests can
            # never read a half-written PDF.
            temporary = path.with_name(name + '.' + uuid.uuid4().hex + '.tmp')
            temporary.write_bytes(data)
            temporary.replace(path)
        return path

    @filesystem_operation
    def create(self, name, data, source, revision):
        pid = uuid.uuid4().hex
        folder = self.root / pid
        folder.mkdir(mode=0o700)

        # The intent row is written first so a crash between the file write
        # and the project insert leaves something for orphan_cleanup to find.
        with self.connect() as conn:
            conn.execute('INSERT INTO artifact_intents VALUES (?,?)', (pid, now()))

        with self.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            self._write_file(pid, 'original.pdf', data)
            conn.execute(
                "INSERT INTO projects (id,name,created,source,current,approved) "
                "VALUES (?,?,?,?,1,NULL)",
                (pid, name, now(), source.model_dump_json()))
            conn.execute("INSERT INTO revisions VALUES (?,1,?,?)",
                         (pid, now(), revision.model_dump_json()))
            conn.execute('DELETE FROM artifact_intents WHERE project=?', (pid,))

        return pid

    def get(self, pid):
        with self.connect() as conn:
            project = conn.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
            if project is None:
                raise KeyError("Project not found.")

            revision = conn.execute(
                "SELECT data FROM revisions WHERE project=? AND number=?",
                (pid, project["current"])).fetchone()

            jobs = []
            for job in conn.execute(
                    "SELECT * FROM jobs WHERE project=? ORDER BY created DESC LIMIT 10", (pid,)):
                jobs.append(dict(job))

            history = []
            for row in conn.execute(
                    "SELECT number,created FROM revisions WHERE project=? ORDER BY number DESC",
                    (pid,)):
                history.append(dict(row))

        # expires_at was added later, so old databases may not have it yet.
        if "expires_at" in project.keys():
            expires_at = project["expires_at"]
        else:
            expires_at = None

        return {
            "id": pid,
            "name": project["name"],
            "expires_at": expires_at,
            "created": project["created"],
            "current_revision": project["current"],
            "approved_revision": project["approved"],
            "source": json.loads(project["source"]),
            "revision": json.loads(revision["data"]),
            "jobs": jobs,
            "history": history,
        }

    def save(self, pid, expected, revision):
        """Write the next revision, but only from the revision the client saw."""
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            project = conn.execute("SELECT current FROM projects WHERE id=?", (pid,)).fetchone()
            if project is None:
                raise KeyError("Project not found.")
            if project["current"] != expected:
                raise Conflict("Project changed in another window or analysis. Reload before saving.")

            conn.execute("INSERT INTO revisions VALUES (?,?,?,?)",
                         (pid, expected + 1, now(), revision.model_dump_json()))
            # Any edit un-approves the project: approval is per revision.
            conn.execute("UPDATE projects SET current=?,approved=NULL WHERE id=?",
                         (expected + 1, pid))
        return expected + 1

    def approve(self, pid, expected):
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            result = conn.execute(
                "UPDATE projects SET approved=current WHERE id=? AND current=?", (pid, expected))
            if not result.rowcount:
                raise Conflict("Revision changed before approval. Reload and review it.")

    def new_job(self, pid, expected):
        jid = uuid.uuid4().hex
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            project = conn.execute("SELECT current FROM projects WHERE id=?", (pid,)).fetchone()
            if not project or project["current"] != expected:
                raise Conflict("Revision changed before analysis. Reload first.")
            running = conn.execute(
                "SELECT 1 FROM jobs WHERE project=? AND status='running'", (pid,)).fetchone()
            if running:
                raise Conflict("An analysis is already running for this project.")

            conn.execute(
                "INSERT INTO jobs VALUES (?,?,?,'running','Starting',NULL,?,?, '{}')",
                (jid, pid, expected, now(), now()))
            if self.database_url:
                conn.execute('INSERT INTO job_leases VALUES (?,?)', (jid, self.worker_id))
        return jid

    def job(self, jid, status="running", stage="", error=None, details=None):
        payload = json.dumps(details) if details is not None else None
        with self.connect() as conn:
            conn.execute(
                "UPDATE jobs SET status=?,stage=?,error=?,updated=?,"
                "details=COALESCE(?,details) WHERE id=? AND status='running'",
                (status, stage, error, now(), payload, jid))

    def checkpoint(self, pid, fingerprint, data, errors):
        cid = uuid.uuid4().hex
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if not conn.execute('SELECT 1 FROM projects WHERE id=?', (pid,)).fetchone():
                raise KeyError("Project deleted or expired.")
            conn.execute("INSERT INTO checkpoints VALUES (?,?,?,?,?,?)",
                         (cid, pid, fingerprint, json.dumps(data), json.dumps(errors), now()))
        return cid

    def get_checkpoint(self, pid, cid):
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM checkpoints WHERE id=? AND project=?", (cid, pid)).fetchone()
        if row is None:
            raise KeyError("Checkpoint not found.")
        return {**dict(row), "data": json.loads(row['data']), "errors": json.loads(row['errors'])}

    def finish_job(self, pid, jid, expected, status, stage, details, error=None, revision=None):
        """Close a job and, if it produced one, apply its revision.

        Cancellation and revision application compete for the same write
        lock, which is why the status is re-read inside the transaction.
        """
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")

            job = conn.execute(
                "SELECT status FROM jobs WHERE id=? AND project=?", (jid, pid)).fetchone()
            if not job or job['status'] != 'running':
                return False

            current = conn.execute(
                "SELECT current FROM projects WHERE id=?", (pid,)).fetchone()['current']

            # Someone saved an edit while the job was running. Keep their
            # edit and mark the result as stale rather than overwrite it.
            if current != expected:
                status = 'stale'
                stage = 'Edits preserved'
                error = 'Project changed during this operation.'
                revision = None

            if revision is not None:
                conn.execute("INSERT INTO revisions VALUES (?,?,?,?)",
                             (pid, expected + 1, now(), revision.model_dump_json()))
                conn.execute("UPDATE projects SET current=?,approved=NULL WHERE id=?",
                             (expected + 1, pid))

            conn.execute(
                "UPDATE jobs SET status=?,stage=?,error=?,updated=?,details=? WHERE id=?",
                (status, stage, error, now(), json.dumps(details), jid))

        return True

    def cancel_job(self, pid, jid):
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT status,created,details FROM jobs WHERE id=? AND project=?",
                (jid, pid)).fetchone()
            if row is None:
                raise KeyError("Job not found.")

            if row['status'] == 'running':
                details = json.loads(row['details'])
                started = datetime.fromisoformat(row['created'])
                details['elapsed_seconds'] = round(
                    (datetime.now(timezone.utc) - started).total_seconds(), 2)
                conn.execute(
                    "UPDATE jobs SET status='cancelled',stage='Cancelled',updated=?,details=? "
                    "WHERE id=?", (now(), json.dumps(details), jid))
                return True

        return False

    def list(self):
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id,name,created,current,approved FROM projects ORDER BY created DESC")
            return [dict(row) for row in rows]

    def original(self, pid):
        with self.connect() as conn:
            if not conn.execute("SELECT 1 FROM projects WHERE id=?", (pid,)).fetchone():
                raise KeyError("Project not found.")
        return self.file(pid, 'original.pdf')

    @filesystem_operation
    def page_preview(self, pid, number):
        """Cache derived pixels locally, under the project's deletion boundary.

        Originals are immutable. These files are never uploaded to object storage;
        a restart can rebuild them. The lock prevents duplicate renders and races
        with deletion. Access checks still run on every HTTP request.
        """
        from .pdf import preview
        original = self.original(pid)
        if number < 1:
            raise ValueError('Page not found.')
        folder = original.parent / 'previews-v1'
        path = folder / f'{number}.png'
        if path.is_file():
            return path.read_bytes()
        data = preview(original, number)
        folder.mkdir(exist_ok=True, mode=0o700)
        temporary = path.with_suffix('.tmp')
        temporary.write_bytes(data)
        temporary.replace(path)
        return data

    def snapshot(self, pid, expected):
        project = self.get(pid)
        if project["current_revision"] != expected or project["approved_revision"] != expected:
            raise Conflict(
                "Export requires the current approved revision. Review and approve this "
                "revision first.")
        return Source.model_validate(project["source"]), Revision.model_validate(project["revision"])

    def add_export(self, pid, expected, data):
        eid = uuid.uuid4().hex
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            project = conn.execute(
                "SELECT current,approved FROM projects WHERE id=?", (pid,)).fetchone()
            if not project:
                raise KeyError("Project deleted or expired.")
            if project["current"] != expected or project["approved"] != expected:
                raise Conflict(
                    "Project changed during export. Approve the new revision and export again.")

            self._write_file(pid, f'{eid}.zip', data)
            conn.execute("INSERT INTO exports VALUES (?,?,?,?)",
                         (eid, pid, expected, now()))
        return eid

    def download(self, pid, eid):
        with self.connect() as conn:
            row = conn.execute(
                "SELECT e.revision,p.current,p.approved FROM exports e "
                "JOIN projects p ON p.id=e.project WHERE e.id=? AND e.project=?",
                (eid, pid)).fetchone()
            if row is None:
                raise KeyError("Export not found.")
            # An old ZIP is not wrong, but handing someone a brief from a
            # revision they already edited is confusing.
            if row["revision"] != row["current"] or row["revision"] != row["approved"]:
                raise Conflict(
                    "This export belongs to an earlier revision. Approve and export the "
                    "current revision.")
        return self.file(pid, f'{eid}.zip')

    @filesystem_operation
    def purge(self, pid):
        """Erase every stored artifact. The janitor also retries orphan files."""
        import shutil

        # Expire the capability first, so a slow object-store delete cannot
        # leave a working link behind.
        with self.connect() as conn:
            if 'expires_at' in self.columns(conn, 'projects'):
                conn.execute('UPDATE projects SET expires_at=? WHERE id=?', (now(), pid))

        with self.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            if self.objects:
                self.objects.delete_project(pid)
            conn.execute(
                'DELETE FROM job_leases WHERE job IN (SELECT id FROM jobs WHERE project=?)',
                (pid,))
            for table in ('revisions', 'jobs', 'checkpoints', 'exports', 'shares', 'publications'):
                if self.table_exists(conn, table):
                    conn.execute(f'DELETE FROM {table} WHERE project=?', (pid,))
            conn.execute('DELETE FROM projects WHERE id=?', (pid,))

        folder = self.root / pid
        if folder.is_dir():
            shutil.rmtree(folder)

        recovery = self.root / 'private-management-links.json'
        if recovery.exists():
            links = []
            for entry in json.loads(recovery.read_text()):
                if entry['id'] != pid:
                    links.append(entry)
            recovery.write_text(json.dumps(links, indent=2))

        from .layout import _layout
        _layout.cache_clear()

        # Reclaim the WAL pages that still hold the deleted rows, but only
        # when nothing else is reading.
        if not self.database_url:
            with self.connect() as conn:
                conn.execute('PRAGMA wal_checkpoint(TRUNCATE)')

    @filesystem_operation
    def orphan_cleanup(self):
        """Delete folders and object prefixes with no project row behind them."""
        import re
        import shutil

        with self.connect() as conn:
            live = set()
            for row in conn.execute('SELECT id FROM projects'):
                live.add(row[0])

        # A folder younger than ten minutes may still be mid-upload.
        cutoff = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()

        with self.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            intents = list(conn.execute(
                'SELECT project FROM artifact_intents WHERE created<?', (cutoff,)))
            for row in intents:
                pid = row['project']
                if pid not in live and self.objects:
                    self.objects.delete_project(pid)
                conn.execute('DELETE FROM artifact_intents WHERE project=?', (pid,))

        for folder in self.root.iterdir():
            if not folder.is_dir():
                continue
            if not re.fullmatch(r'[0-9a-f]{32}', folder.name):
                continue
            if folder.name in live:
                continue
            if time.time() - folder.stat().st_mtime > 120:
                shutil.rmtree(folder)
