"""Publishing and the public read-only view.

Publishing is a copy, not a pointer. When the organizer approves revision 4
and publishes it, the source bytes and the revision JSON are written into a
publication row and never touched again. Editing the project afterwards
cannot change what a shared link shows, which is the whole point: a link that
was sent to a team has to keep meaning what it meant.

Share access never reads a draft revision. Every public route goes through
snapshot(), which resolves a token to one publication row.
"""
import asyncio
import json
import secrets
import uuid

from fastapi import HTTPException
from fastapi.responses import Response, FileResponse
from pydantic import BaseModel, Field

from .store import now, Conflict
from .models import Source, Revision
from .pdf import preview, member_pdf, assigned_ranges


class Publish(BaseModel):
    expected_revision: int = Field(ge=1)
    note: str = Field(default='', max_length=1000)


def install_sharing(app, store):
    with store.connect() as conn:
        conn.executescript('''
            CREATE TABLE IF NOT EXISTS shares (
                project TEXT PRIMARY KEY,
                token TEXT UNIQUE NOT NULL,
                latest TEXT,
                active INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS publications (
                id TEXT PRIMARY KEY,
                project TEXT NOT NULL,
                token TEXT NOT NULL,
                revision INTEGER NOT NULL,
                created TEXT NOT NULL,
                data TEXT NOT NULL,
                note TEXT NOT NULL
            )
        ''')

    def state(pid):
        store.get(pid)
        with store.connect() as conn:
            row = conn.execute(
                'SELECT s.*,p.revision,p.created FROM shares s '
                'LEFT JOIN publications p ON p.id=s.latest WHERE s.project=?',
                (pid,)).fetchone()

        live = bool(row and row['active'] and row['latest'])
        if live:
            url = '/#/share/' + row['token']
        else:
            url = None

        return {
            'published': live,
            'revision': row['revision'] if row else None,
            'created': row['created'] if row else None,
            'url': url,
        }

    @app.get('/api/projects/{pid}/publication')
    def publication(pid: str):
        return state(pid)

    @app.post('/api/projects/{pid}/publish')
    def publish(pid: str, body: Publish):
        with store.connect() as conn:
            # One writer at a time, so two publish clicks cannot create two
            # "latest" rows.
            conn.execute('BEGIN IMMEDIATE')

            project = conn.execute('SELECT * FROM projects WHERE id=?', (pid,)).fetchone()
            if not project:
                raise KeyError('Project not found.')

            # Publishing a revision that is not the approved one is how a
            # half-finished edit leaks to the team.
            if project['current'] != body.expected_revision or project['approved'] != body.expected_revision:
                raise Conflict('Review and approve the current revision before publishing.')

            row = conn.execute(
                'SELECT data FROM revisions WHERE project=? AND number=?',
                (pid, project['current'])).fetchone()

            from .validation import validate
            errors = validate(
                Revision.model_validate_json(row['data']),
                Source.model_validate_json(project['source']),
                final=True)
            if errors:
                raise HTTPException(422, errors)

            existing = conn.execute('SELECT * FROM shares WHERE project=?', (pid,)).fetchone()
            if existing and existing['active']:
                # Keep the token: people already have the link.
                token = existing['token']
            else:
                token = secrets.token_urlsafe(32)

            sid = uuid.uuid4().hex

            # Source and revision are copied in together. Reading a share
            # never has to resolve "the current revision".
            data = json.dumps({
                'name': project['name'],
                'source': json.loads(project['source']),
                'revision': json.loads(row['data']),
            })

            conn.execute(
                'INSERT INTO publications VALUES (?,?,?,?,?,?,?)',
                (sid, pid, token, project['current'], now(), data, body.note))
            conn.execute(
                'INSERT INTO shares VALUES (?,?,?,1) '
                'ON CONFLICT(project) DO UPDATE SET token=excluded.token, '
                'latest=excluded.latest, active=1',
                (pid, token, sid))

        return state(pid)

    @app.post('/api/projects/{pid}/revoke-share')
    def revoke(pid: str):
        store.get(pid)
        with store.connect() as conn:
            conn.execute('UPDATE shares SET active=0 WHERE project=?', (pid,))
        return state(pid)

    @app.post('/api/projects/{pid}/rotate-share')
    def rotate(pid: str):
        """Same content, new token. For when a link went to the wrong chat."""
        with store.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')

            share = conn.execute(
                'SELECT * FROM shares WHERE project=? AND active=1', (pid,)).fetchone()
            if not share or not share['latest']:
                raise Conflict('Publish a revision before rotating its link.')

            old = conn.execute(
                'SELECT * FROM publications WHERE id=?', (share['latest'],)).fetchone()

            token = secrets.token_urlsafe(32)
            sid = uuid.uuid4().hex
            conn.execute(
                'INSERT INTO publications VALUES (?,?,?,?,?,?,?)',
                (sid, pid, token, old['revision'], now(), old['data'], old['note']))
            conn.execute(
                'UPDATE shares SET token=?,latest=? WHERE project=?', (token, sid, pid))

        return state(pid)

    def snapshot(token, sid=None):
        """Token -> (publication row, decoded data, latest snapshot id)."""
        if len(token) > 128:
            raise KeyError('Shared brief not found or revoked.')

        with store.connect() as conn:
            share = conn.execute(
                'SELECT * FROM shares WHERE token=? AND active=1', (token,)).fetchone()
            if not share:
                raise KeyError('Shared brief not found or revoked.')

            # The token must match the publication too, otherwise an old
            # token could read a newer snapshot.
            row = conn.execute(
                'SELECT * FROM publications WHERE id=? AND token=? AND project=?',
                (sid or share['latest'], token, share['project'])).fetchone()
            if not row:
                raise KeyError('Published snapshot not found.')

        # Deleted or expired projects must not serve a cached publication.
        store.get(share['project'])
        return dict(row), json.loads(row['data']), share['latest']

    def project_view(token, sid=None):
        publication_row, data, latest = snapshot(token, sid)
        rev = Revision.model_validate(data['revision'])
        src = Source.model_validate(data['source'])

        from .layout import source_layout

        # Deliberately not included: job history, prompts, private review
        # issues and resolutions, revision history, notes. A shared link shows
        # the split, not the organizer's working state.
        requirements = []
        for requirement in rev.requirements:
            if requirement.category == 'shared':
                pass
            elif requirement.category == 'assignable' and requirement.selected:
                pass
            else:
                continue

            entry = requirement.model_dump(include={
                'id', 'title', 'description', 'deliverables', 'refs', 'context_refs',
                'category', 'owner', 'effort', 'scope', 'selected', 'tasks'})

            if requirement.category == 'assignable':
                entry['highlight_refs'] = [
                    ref.model_dump() for ref in assigned_ranges(rev, requirement)]
            else:
                entry['highlight_refs'] = []
            requirements.append(entry)

        # Only dependencies whose both ends are visible in the shared view.
        dependencies = []
        for dependency in rev.dependencies:
            visible = True
            for endpoint in (dependency.source, dependency.target):
                found = False
                for requirement in rev.requirements:
                    if requirement.id == endpoint and requirement.selected:
                        found = True
                if not found:
                    visible = False
            if visible:
                dependencies.append(dependency.model_dump())

        return {
            'snapshot_id': publication_row['id'],
            'latest_snapshot_id': latest,
            'revision_number': publication_row['revision'],
            'published_at': publication_row['created'],
            'name': data['name'],
            'expires_at': store.get(publication_row['project'])['expires_at'],
            'project_deadline': rev.project_deadline,
            'project_type': rev.project_type,
            'source': src.model_dump(),
            'layout': source_layout(src),
            'note': publication_row['note'],
            'members': [m.model_dump() for m in rev.members],
            'requirements': requirements,
            'dependencies': dependencies,
        }

    @app.get('/api/shared/{token}')
    def shared(token: str):
        return project_view(token)

    @app.get('/api/shared/{token}/snapshots/{sid}')
    def shared_version(token: str, sid: str):
        return project_view(token, sid)

    @app.get('/api/shared/{token}/snapshots/{sid}/source.pdf')
    def source_pdf(token: str, sid: str):
        publication_row, _, _ = snapshot(token, sid)
        return FileResponse(
            store.original(publication_row['project']),
            media_type='application/pdf',
            filename='original-assignment.pdf')

    @app.get('/api/shared/{token}/snapshots/{sid}/pages/{page}.png')
    async def page_image(token: str, sid: str, page: int):
        publication_row, data, _ = snapshot(token, sid)
        if not 1 <= page <= len(data['source']['pages']):
            raise HTTPException(404, 'Page not found.')
        png = await asyncio.to_thread(
            preview, store.original(publication_row['project']), page)
        return Response(png, media_type='image/png')

    @app.get('/api/shared/{token}/snapshots/{sid}/members/{member}/highlighted.pdf')
    async def highlighted(token: str, sid: str, member: str):
        publication_row, data, _ = snapshot(token, sid)
        rev = Revision.model_validate(data['revision'])

        known = set()
        for candidate in rev.members:
            known.add(candidate.id)
        if member not in known:
            raise KeyError('Member not found.')

        content = await asyncio.to_thread(
            member_pdf,
            store.original(publication_row['project']),
            Source.model_validate(data['source']),
            rev,
            publication_row['revision'],
            member)
        return Response(
            content,
            media_type='application/pdf',
            headers={'Content-Disposition':
                     'attachment; filename="my-highlighted-assignment.pdf"'})
