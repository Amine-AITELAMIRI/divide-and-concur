"""One SQLite file and one folder of files per project."""
import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .models import Revision, Source


def now():
    return datetime.now(timezone.utc).isoformat()


class Conflict(ValueError):
    """The caller's view of the project is out of date."""


class Store:
    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.db = root / "organizer.sqlite3"
        with self.connect() as conn:
            conn.execute('PRAGMA journal_mode=WAL')
            conn.executescript('''
            CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, created TEXT NOT NULL,
                source TEXT NOT NULL, current INTEGER NOT NULL, approved INTEGER);
            CREATE TABLE IF NOT EXISTS revisions (
                project TEXT NOT NULL, number INTEGER NOT NULL, created TEXT NOT NULL,
                data TEXT NOT NULL, PRIMARY KEY(project,number));
            CREATE TABLE IF NOT EXISTS exports (
                id TEXT PRIMARY KEY, project TEXT NOT NULL,
                revision INTEGER NOT NULL, created TEXT NOT NULL);
            ''')

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.db, timeout=20)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def create(self, name, data, source, revision):
        pid = uuid.uuid4().hex
        folder = self.root / pid
        folder.mkdir(mode=0o700)
        (folder / 'original.pdf').write_bytes(data)
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO projects (id,name,created,source,current,approved) "
                "VALUES (?,?,?,?,1,NULL)",
                (pid, name, now(), source.model_dump_json()))
            conn.execute("INSERT INTO revisions VALUES (?,1,?,?)",
                         (pid, now(), revision.model_dump_json()))
        return pid

    def get(self, pid):
        with self.connect() as conn:
            project = conn.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
            if project is None:
                raise KeyError("Project not found.")
            revision = conn.execute(
                "SELECT data FROM revisions WHERE project=? AND number=?",
                (pid, project["current"])).fetchone()
        return {
            "id": pid,
            "name": project["name"],
            "created": project["created"],
            "current_revision": project["current"],
            "approved_revision": project["approved"],
            "source": json.loads(project["source"]),
            "revision": json.loads(revision["data"]),
        }

    def save(self, pid, expected, revision):
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            project = conn.execute("SELECT current FROM projects WHERE id=?", (pid,)).fetchone()
            if project is None:
                raise KeyError("Project not found.")
            if project["current"] != expected:
                raise Conflict("Project changed in another window. Reload before saving.")
            conn.execute("INSERT INTO revisions VALUES (?,?,?,?)",
                         (pid, expected + 1, now(), revision.model_dump_json()))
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

    def snapshot(self, pid, expected):
        """The approved revision, or an error explaining what is missing."""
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
            (self.root / pid / f'{eid}.zip').write_bytes(data)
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
        return self.root / pid / f'{eid}.zip'

    def original(self, pid):
        with self.connect() as conn:
            if not conn.execute("SELECT 1 FROM projects WHERE id=?", (pid,)).fetchone():
                raise KeyError("Project not found.")
        return self.root / pid / 'original.pdf'
