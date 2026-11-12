"""The HTTP layer: one FastAPI app, one project per URL, no accounts.

Everything user-facing goes through here. The interesting parts are:

  * the middleware, which is where project access is actually enforced
  * the revision check on every write, so two tabs cannot clobber each other
  * the background job runner, which is the only place an AI call happens

The order matters. The middleware resolves a project id from either the
private route or a public share token and rejects expired projects before any
handler sees the request.
"""
import asyncio
import os
import uuid
import time
import inspect
import re
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Request
from fastapi.responses import FileResponse, Response, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .models import (Revision, Source, Requirement, SourceRange, Member, COLORS, Edit,
                     Version, Approval, Split, Merge, ProjectRecord, ProjectSummary,
                     ExportRecord, AnalysisRequest, Rebalance)
from .store import Store, Conflict, now
from .pdf import prepare_upload, extract, PDFError, export_zip, MAX_BYTES
from .validation import validate, metrics, distribution_errors, is_unclassified
from .ai import provider_info, PROVIDERS, AnalysisError, request_timeout
from .async_provider import AsyncProvider
from .drafts import Draft, Repair, Audit, payload, fingerprint, resolve, apply_repair
from .planning import fingerprint as planning_fingerprint, PROMPT_VERSION as PLANNING_VERSION
from .planning_jobs import run_planning
from .planning_validation import normalize_edit, sync_source_records
from .allocation import allocate

ROOT = Path(__file__).resolve().parent.parent


def create_app(data_dir=None, provider_factory=None, operation_timeout=None, auth_required=True):
    """Build the app.

    The keyword arguments exist for tests: a temp data directory, a fake
    provider, and a short timeout. Production passes none of them.
    """
    if operation_timeout is None:
        operation_timeout = request_timeout()

    store = Store(Path(data_dir or os.environ.get("ORGANIZER_DATA_DIR", ROOT / ".data")))
    from .budget import Budget
    budget = Budget(store)

    # Every in-flight generation task, plus a job-id lookup so cancel can
    # reach the right task.
    tasks = set()
    job_tasks = {}

    async def erase(pid):
        """Cancel whatever is running, then delete the project for real."""
        def running_jobs():
            with store.connect() as conn:
                return [row[0] for row in conn.execute(
                    "SELECT id FROM jobs WHERE project=? AND status='running'", (pid,))]
        running_ids = await asyncio.to_thread(running_jobs)

        pending = []
        for job_id in running_ids:
            if job_id in job_tasks:
                pending.append(job_tasks[job_id])
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

        # The purge touches files, so keep it off the event loop.
        await asyncio.to_thread(store.purge, pid)
        access.requests.pop("analysis:" + pid, None)

    async def cleanup():
        await asyncio.to_thread(store.heartbeat)
        def expired_projects():
            with store.connect() as conn:
                return conn.execute('SELECT id FROM projects WHERE expires_at<=?', (now(),)).fetchall()
        for row in await asyncio.to_thread(expired_projects):
            await erase(row[0])
        await asyncio.to_thread(store.orphan_cleanup)

    async def janitor():
        while True:
            await asyncio.sleep(60)
            try:
                await cleanup()
            except Exception:
                import logging
                logging.getLogger(__name__).exception('Project cleanup failed; will retry.')

    @asynccontextmanager
    async def lifespan(app):
        await cleanup()
        sweeper = asyncio.create_task(janitor())
        yield
        sweeper.cancel()
        await asyncio.gather(sweeper, return_exceptions=True)

        # Anything still running when the process goes down is left
        # retryable, not half-applied.
        pending = list(tasks)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        await asyncio.to_thread(store.close)

    app = FastAPI(title="Project Organizer", lifespan=lifespan)

    from .capabilities import Capabilities, COOKIE, expiry
    access = Capabilities(store, enabled=auth_required)
    app.state.access = access
    app.state.store = store
    app.state.cleanup = cleanup

    allowed_hosts = ["127.0.0.1", "localhost", "[::1]", "testserver"]
    for extra in os.environ.get("ORGANIZER_ALLOWED_HOSTS", "").split(","):
        if extra.strip():
            allowed_hosts.append(extra.strip())
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts)

    @app.middleware("http")
    async def local_origin(request: Request, call_next):
        """Access control, expiry, and the response headers.

        This runs before every handler, which is the point: a new endpoint
        cannot accidentally skip the project check.
        """
        origin = request.headers.get("origin")
        if origin:
            from urllib.parse import urlparse
            parsed = urlparse(origin)
            public_origins = set()
            for value in os.environ.get('ORGANIZER_PUBLIC_ORIGIN', '').split(','):
                if value.strip():
                    public_origins.add(value.strip().rstrip('/'))
            same_host = parsed.netloc == request.headers.get("host")
            if parsed.scheme not in ("http", "https") or (not same_host and origin not in public_origins):
                return JSONResponse({"detail": "Cross-origin access is disabled."}, status_code=403)

        path = request.url.path
        private = re.match(r'^/api/projects/([^/]+)(?:/|$)', path)
        shared = re.match(r'^/api/shared/([^/]+)(?:/|$)', path)

        def check_access():
            # Database network I/O must not block unrelated requests on the
            # ASGI event loop. Keep all capability and expiry checks uncached.
            pid = private[1] if private else None
            if shared:
                with store.connect() as conn:
                    row = conn.execute(
                        'SELECT project FROM shares WHERE token=? AND active=1', (shared[1],)).fetchone()
                pid = row[0] if row else None
            if pid:
                with store.connect() as conn:
                    row = conn.execute('SELECT expires_at FROM projects WHERE id=?', (pid,)).fetchone()
                if row and row[0] <= now():
                    return pid, False
            return None, not private or access.authorized(request, private[1])

        if private or shared:
            expired_pid, authorized = await asyncio.to_thread(check_access)
            if expired_pid:
                await erase(expired_pid)
                return JSONResponse(
                    {'detail': 'This project expired and its data was deleted.'},
                    status_code=410, headers={'Cache-Control': 'no-store'})
            if not authorized:
                return JSONResponse(
                    {'detail': 'Open the private management link to edit this project.'},
                    status_code=401, headers={'Cache-Control': 'no-store'})

        if path == '/api/projects' and request.method == 'GET' and auth_required:
            return JSONResponse(
                {'detail': 'Projects are private. Use your management link.'}, status_code=401)

        if path.startswith('/api/auth/'):
            return JSONResponse(
                {'detail': 'Accounts are no longer used. Open your private management link.'},
                status_code=404)

        if request.method not in ('GET', 'HEAD', 'OPTIONS'):
            if request.headers.get('sec-fetch-site') == 'cross-site':
                return JSONResponse({'detail': 'Cross-site requests are disabled.'}, status_code=403)

        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers.setdefault("Cache-Control", "no-store")
        response.headers['X-Frame-Options'] = 'DENY'
        if os.environ.get('ORGANIZER_SECURE_COOKIES') == '1':
            response.headers['Strict-Transport-Security'] = 'max-age=31536000'
        response.headers['Content-Security-Policy'] = (
            "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
            "script-src 'self'; font-src 'self'; connect-src 'self'; frame-ancestors 'none'; "
            "base-uri 'self'; form-action 'self'")
        return response

    # ---- health and housekeeping ----------------------------------------

    @app.get('/api/health')
    def health():
        return {'ok': True}

    @app.post('/api/internal/cleanup')
    async def scheduled_cleanup(request: Request):
        """Called by the Cloudflare Worker. Secret compared in constant time."""
        import secrets
        secret = os.environ.get('ORGANIZER_CLEANUP_SECRET', '')
        supplied = request.headers.get('authorization', '')
        if not secret or not secrets.compare_digest(supplied, 'Bearer ' + secret):
            raise HTTPException(404, 'Not found.')
        await cleanup()
        return {'ok': True}

    from pydantic import BaseModel, Field

    class ManagementLink(BaseModel):
        project_id: str = Field(pattern=r'^[0-9a-f]{32}$')
        token: str = Field(min_length=20, max_length=128)

    @app.post('/api/manage/open')
    async def open_management(body: ManagementLink, request: Request):
        """Exchange the fragment token for a project-scoped cookie."""
        access.limit('open:' + (request.client.host if request.client else 'unknown'), 60, 60)

        with store.connect() as conn:
            row = conn.execute(
                'SELECT expires_at FROM projects WHERE id=?', (body.project_id,)).fetchone()
        if row and row[0] <= now():
            await erase(body.project_id)

        if not access.valid(body.project_id, body.token):
            raise HTTPException(404, 'This management link is invalid, expired or deleted.')

        result = JSONResponse({'id': body.project_id})
        access.cookie(result, body.project_id, body.token)
        return result

    @app.delete('/api/projects/{pid}')
    async def delete_project(pid: str):
        await erase(pid)
        result = JSONResponse({'deleted': True})
        result.delete_cookie(COOKIE, path='/api/projects/' + pid)
        return result

    @app.post('/api/projects/{pid}/extend')
    def extend_project(pid: str, request: Request):
        # Renewal is explicit. If public reads renewed the project, a link
        # shared once would never expire.
        with store.connect() as conn:
            updated = conn.execute(
                'UPDATE projects SET expires_at=? WHERE id=? AND expires_at>?',
                (expiry(), pid, now()))
            if not updated.rowcount:
                raise HTTPException(410, 'This project expired or was deleted.')
        result = JSONResponse({'expires_at': store.get(pid)['expires_at']})
        access.cookie(result, pid, request.cookies.get(COOKIE, ''))
        return result

    from .sharing import install_sharing
    install_sharing(app, store)

    # ---- error shapes ----------------------------------------------------

    @app.exception_handler(Conflict)
    async def conflict(_, exc):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(KeyError)
    async def missing(_, exc):
        return JSONResponse({"detail": str(exc.args[0])}, status_code=404)

    @app.exception_handler(PDFError)
    async def pdf_error(_, exc):
        return JSONResponse({"detail": str(exc)}, status_code=422)

    @app.exception_handler(AnalysisError)
    async def ai_error(_, exc):
        return JSONResponse({"detail": str(exc)}, status_code=422)

    # ---- helpers ---------------------------------------------------------

    def check_version(project_record, expected):
        """Optimistic concurrency. Two tabs, one winner."""
        if project_record["current_revision"] != expected:
            raise Conflict("Revision changed. Reload the saved project before continuing.")

    def project(pid):
        """A project record plus everything derived from it.

        Derived, not stored: validation, metrics and layout are recomputed on
        read so a stale cache can never disagree with the revision.
        """
        record = store.get(pid)
        revision = Revision.model_validate(record["revision"])
        source = Source.model_validate(record["source"])

        from .source_review import source_checks
        record["source_checks"] = source_checks(revision, source)

        from .layout import reviewed_layout
        record["layout"] = reviewed_layout(revision, source)
        record["metrics"] = metrics(revision)
        record["validation"] = validate(revision, source, final=True)
        return record

    # ---- reads -----------------------------------------------------------

    @app.get("/api/status")
    def status():
        selected = provider_info()
        return {
            "provider": selected["id"],
            "provider_label": selected["label"],
            "model": selected["model"],
            "key_configured": selected["key_configured"],
            "providers": [provider_info(name) for name in PROVIDERS],
            "test_provider": provider_factory is not None,
            "input_token_limit": int(os.environ.get("ORGANIZER_INPUT_TOKENS", "90000")),
        }

    @app.get("/api/projects", response_model=list[ProjectSummary])
    def projects():
        return store.list()

    @app.post("/api/projects", status_code=201, response_model=ProjectRecord)
    async def upload(request: Request, response: Response,
                     file: UploadFile = File(...), name: str = Form("Untitled assignment")):
        access.limit(
            "upload:" + (request.client.host if request.client else "unknown"),
            int(os.environ.get("ORGANIZER_UPLOADS_PER_HOUR", "10")))

        # Read in bounded chunks. A multipart body is not size-limited by
        # anything we control.
        data = bytearray()
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            data.extend(chunk)
            if len(data) > MAX_BYTES:
                raise PDFError("PDF exceeds the 30 MB upload limit.")

        pdf_data, upload_kind = await asyncio.to_thread(prepare_upload, bytes(data))
        source = await asyncio.to_thread(extract, pdf_data)
        source.upload_kind = upload_kind

        # Start with every passage as an unassigned, needs-review requirement
        # so the organizer can also work entirely by hand.
        requirements = []
        for i, passage in enumerate(source.passages):
            requirements.append(Requirement(
                id=f"r{i + 1}",
                refs=[SourceRange(passage_id=passage.id, start=0, end=len(passage.text))],
                category="assignable",
                needs_review=True,
            ))
        revision = Revision(
            members=[
                Member(id="member-1", name="Member 1", target=50, color=COLORS[0]),
                Member(id="member-2", name="Member 2", target=50, color=COLORS[1]),
            ],
            requirements=requirements,
        )

        pid = store.create(name.strip()[:120] or "Untitled assignment", pdf_data, source, revision)
        if upload_kind == "image":
            # Keep the original image too; the wrapped PDF is a derived copy.
            store.put_file(pid, 'uploaded-image', bytes(data))

        token = access.issue(pid)
        access.cookie(response, pid, token)

        result = project(pid)
        result['management_url'] = f'/#/manage/{pid}/{token}'
        return result

    @app.post('/api/samples/midnight-shuttle', status_code=201, response_model=ProjectRecord)
    def create_sample(request: Request, response: Response):
        from .sample import sample_project
        # Use the upload quota too: samples still consume storage, not AI.
        access.limit(
            'upload:' + (request.client.host if request.client else 'unknown'),
            int(os.environ.get('ORGANIZER_UPLOADS_PER_HOUR', '10')))
        pdf, source, revision = sample_project()
        pid = store.create('The Midnight Shuttle Challenge', pdf, source, revision)
        token = access.issue(pid)
        access.cookie(response, pid, token)
        result = project(pid)
        result['management_url'] = f'/#/manage/{pid}/{token}'
        return result

    @app.get("/api/projects/{pid}", response_model=ProjectRecord)
    def get_project(pid: str):
        return project(pid)

    @app.get("/api/projects/{pid}/source.pdf")
    def original(pid: str):
        return FileResponse(store.original(pid), media_type="application/pdf",
                            filename="original-assignment.pdf")

    @app.get("/api/projects/{pid}/uploaded-image")
    def uploaded_image(pid: str):
        store.get(pid)
        path = store.file(pid, 'uploaded-image')
        if not path.is_file():
            raise HTTPException(404, "No image upload for this project.")
        is_png = path.read_bytes()[:8] == b'\x89PNG\r\n\x1a\n'
        return FileResponse(
            path,
            media_type="image/png" if is_png else "image/jpeg",
            filename="original-assignment.png" if is_png else "original-assignment.jpg")

    @app.get("/api/projects/{pid}/pages/{number}.png")
    def page_preview(pid: str, number: int, request: Request):
        from .previews import image_response
        try:
            png = store.page_preview(pid, number)
        except (ValueError, IndexError):
            raise HTTPException(404, "Page not found.")
        return image_response(png, request)

    # ---- edits -----------------------------------------------------------

    @app.put("/api/projects/{pid}/revision", response_model=ProjectRecord)
    def edit(pid: str, edit: Edit):
        record = store.get(pid)
        check_version(record, edit.expected_revision)
        try:
            edit.revision = normalize_edit(Revision.model_validate(record['revision']), edit.revision)
        except ValueError as exc:
            raise HTTPException(422, str(exc))

        errors = validate(edit.revision, Source.model_validate(record["source"]))
        if errors:
            raise HTTPException(422, errors)

        store.save(pid, edit.expected_revision, edit.revision)
        return project(pid)

    @app.post("/api/projects/{pid}/rebalance")
    def rebalance(pid: str, body: Rebalance):
        record = store.get(pid)
        check_version(record, body.expected_revision)
        rev = Revision.model_validate(record['revision'])
        if rev.format_version != 3:
            raise HTTPException(422, 'Generate a scored proposal first.')

        try:
            result = allocate(rev)
        except ValueError as exc:
            raise HTTPException(422, str(exc))

        errors = validate(result, Source.model_validate(record['source']))
        if errors:
            raise HTTPException(422, errors)

        if body.apply:
            store.save(pid, body.expected_revision, result)
            return project(pid)

        changes = []
        for requirement in result.requirements:
            before = None
            for old in rev.requirements:
                if old.id == requirement.id:
                    before = old.owner
                    break
            if requirement.owner != before:
                changes.append({'id': requirement.id, 'before': before, 'after': requirement.owner})

        return {
            'base_revision': body.expected_revision,
            'revision': result.model_dump(),
            'metrics': metrics(result),
            'changes': changes,
        }

    @app.post("/api/projects/{pid}/split", response_model=ProjectRecord)
    def split(pid: str, body: Split):
        record = store.get(pid)
        check_version(record, body.expected_revision)
        rev = Revision.model_validate(record["revision"])

        if rev.format_version == 3:
            return _split_classification(pid, body, record, rev)

        requirement = None
        for candidate in rev.requirements:
            if candidate.id == body.requirement_id:
                requirement = candidate
        if not requirement or body.ref_index >= len(requirement.refs):
            raise HTTPException(422, "Select an existing source range.")
        if requirement.inseparable or not body.confirm_independent:
            raise HTTPException(
                422,
                "This requirement is inseparable or independence has not been confirmed. "
                "Do not invent subrequirements.")

        ref = requirement.refs[body.ref_index]
        if not ref.start <= body.offset <= ref.end:
            raise HTTPException(422, "Split must be at a source boundary.")
        first_is_empty = body.ref_index == 0 and body.offset == ref.start
        last_is_empty = body.ref_index == len(requirement.refs) - 1 and body.offset == ref.end
        if first_is_empty or last_is_empty:
            raise HTTPException(422, "Both sides of a split need source text.")

        source = Source.model_validate(record["source"])
        passage = None
        for candidate in source.passages:
            if candidate.id == ref.passage_id:
                passage = candidate

        # A split has to land on a word boundary, otherwise the two halves
        # quote half a word and the highlights look broken.
        boundaries = {ref.start, ref.end}
        for word in passage.words:
            boundaries.add(word.start)
            boundaries.add(word.end)
        if body.offset not in boundaries:
            raise HTTPException(422, "Choose an existing word boundary.")

        a = requirement.model_copy(deep=True)
        b = requirement.model_copy(deep=True)

        a.refs = requirement.refs[:body.ref_index]
        if body.offset > ref.start:
            a.refs = a.refs + [ref.model_copy(update={"end": body.offset})]

        b.refs = []
        if body.offset < ref.end:
            b.refs = [ref.model_copy(update={"start": body.offset})]
        b.refs = b.refs + requirement.refs[body.ref_index + 1:]

        b.id = "r-" + uuid.uuid4().hex[:12]
        a.effort = requirement.effort / 2
        b.effort = a.effort

        # Generated text would be an invention, so both halves go back to the
        # organizer with their descriptions cleared.
        for part in (a, b):
            part.title = ''
            part.description = ''
            part.deliverables = []
        a.needs_review = True
        b.needs_review = True

        index = rev.requirements.index(requirement)
        rev.requirements[index:index + 1] = [a, b]
        rev.notes.append(
            "Source-boundary split: review relative effort and dependencies of both excerpts; "
            "no new task text was generated.")

        errors = validate(rev, source)
        if errors:
            raise HTTPException(422, errors)
        store.save(pid, body.expected_revision, rev)
        return project(pid)

    def _split_classification(pid, body, record, rev):
        """v3 splits a source classification, not a task."""
        classification = None
        for candidate in rev.classifications:
            if candidate.id == body.requirement_id:
                classification = candidate
        if not classification or body.ref_index >= len(classification.refs):
            raise HTTPException(422, 'Select a source classification boundary.')

        ref = classification.refs[body.ref_index]
        source = Source.model_validate(record['source'])
        passage = None
        for candidate in source.passages:
            if candidate.id == ref.passage_id:
                passage = candidate

        boundaries = {ref.start, ref.end}
        for word in passage.words:
            boundaries.add(word.start)
            boundaries.add(word.end)
        interior = ref.start < body.offset < ref.end
        if not body.confirm_independent or body.offset not in boundaries or not interior:
            raise HTTPException(422, 'Choose an interior word boundary.')

        second = classification.model_copy(deep=True)
        second.id = 'c-' + uuid.uuid4().hex[:12]
        second.refs = [ref.model_copy(update={'start': body.offset})]
        second.refs = second.refs + classification.refs[body.ref_index + 1:]

        classification.refs = classification.refs[:body.ref_index]
        classification.refs = classification.refs + [ref.model_copy(update={'end': body.offset})]

        index = rev.classifications.index(classification)
        rev.classifications.insert(index + 1, second)
        rev.planning_check_stale = True
        sync_source_records(rev)

        errors = validate(rev, source)
        if errors:
            raise HTTPException(422, errors)
        store.save(pid, body.expected_revision, rev)
        return project(pid)

    @app.post("/api/projects/{pid}/merge", response_model=ProjectRecord)
    def merge(pid: str, body: Merge):
        record = store.get(pid)
        check_version(record, body.expected_revision)
        rev = Revision.model_validate(record["revision"])

        if rev.format_version == 3:
            selected = []
            for classification in rev.classifications:
                if classification.id in body.requirement_ids:
                    selected.append(classification)

            distinct = len(set(body.requirement_ids))
            categories = set()
            for classification in selected:
                categories.add(classification.category)
            if len(selected) != distinct or len(selected) < 2 or len(categories) != 1:
                raise HTTPException(422, 'Select source classifications of the same category.')

            first = selected[0]
            first.refs = [ref for classification in selected for ref in classification.refs]
            first.task_ids = list(dict.fromkeys(
                task_id for classification in selected for task_id in classification.task_ids))

            rev.classifications = [c for c in rev.classifications if c not in selected[1:]]
            rev.planning_check_stale = True
            sync_source_records(rev)

            errors = validate(rev, Source.model_validate(record['source']))
            if errors:
                raise HTTPException(422, errors)
            store.save(pid, body.expected_revision, rev)
            return project(pid)

        selected = []
        for requirement in rev.requirements:
            if requirement.id in body.requirement_ids:
                selected.append(requirement)

        distinct = len(set(body.requirement_ids))
        if len(selected) != distinct or len(selected) < 2:
            raise HTTPException(422, "Select at least two existing requirements.")

        categories = set()
        owners = set()
        for requirement in selected:
            categories.add(requirement.category)
            owners.add(requirement.owner)
        if len(categories) > 1 or len(owners) > 1:
            raise HTTPException(
                422, "Merge requires the same category and owner. Reassign or recategorize first.")

        first = selected[0]
        ids = set()
        for requirement in selected:
            ids.add(requirement.id)

        descriptions = []
        for requirement in selected:
            if requirement.description:
                descriptions.append(requirement.description)
        description = '\n\n'.join(descriptions)
        if len(description) > 2500:
            raise HTTPException(422, 'Combined descriptions are too long. Shorten them before merging.')
        first.description = description

        first.deliverables = [d for requirement in selected for d in requirement.deliverables]
        first.refs = [ref for requirement in selected for ref in requirement.refs]

        context = {}
        for requirement in selected:
            for ref in requirement.context_refs:
                context[(ref.passage_id, ref.start, ref.end)] = ref
        first.context_refs = list(context.values())

        merged_effort = 0
        for requirement in selected:
            merged_effort += requirement.effort
        if merged_effort > 1000:
            raise HTTPException(
                422, "Merged relative effort exceeds 1,000. Reduce the weights before merging.")
        first.effort = merged_effort

        first.inseparable = any(requirement.inseparable for requirement in selected)
        first.needs_review = True

        rev.requirements = [r for r in rev.requirements if r.id not in ids or r.id == first.id]
        for dependency in rev.dependencies:
            if dependency.source in ids:
                dependency.source = first.id
            if dependency.target in ids:
                dependency.target = first.id
        rev.dependencies = [d for d in rev.dependencies if d.source != d.target]

        errors = validate(rev, Source.model_validate(record["source"]))
        if errors:
            raise HTTPException(422, errors)
        store.save(pid, body.expected_revision, rev)
        return project(pid)

    # ---- approval and export ---------------------------------------------

    @app.post("/api/projects/{pid}/approve", response_model=ProjectRecord)
    def approve(pid: str, body: Approval):
        record = store.get(pid)
        check_version(record, body.expected_revision)
        rev = Revision.model_validate(record["revision"])

        if is_unclassified(rev):
            raise HTTPException(
                422,
                "No task allocation yet. Generate a proposal, or review and assign source "
                "passages manually, before approving.")

        errors = validate(rev, Source.model_validate(record["source"]), final=True)

        distribution = distribution_errors(rev)
        if distribution and not body.acknowledge_imbalance:
            errors += distribution
            errors.append(
                "Explicitly acknowledge the distribution compromise or assign work before approval.")

        if metrics(rev)["compromises"] and not body.acknowledge_imbalance:
            errors.append("Acknowledge the distribution compromise before approval.")

        if errors:
            raise HTTPException(422, errors)

        store.approve(pid, body.expected_revision)
        return project(pid)

    @app.post("/api/projects/{pid}/exports", response_model=ExportRecord)
    async def export(pid: str, body: Version):
        source, rev = store.snapshot(pid, body.expected_revision)
        # Building the ZIP is CPU work, so it goes to a thread.
        data = await asyncio.to_thread(
            export_zip, store.original(pid), source, rev, body.expected_revision)
        eid = store.add_export(pid, body.expected_revision, data)
        return {
            "id": eid,
            "revision": body.expected_revision,
            "url": f"/api/projects/{pid}/exports/{eid}.zip",
        }

    @app.get("/api/projects/{pid}/exports/{eid}.zip")
    def download(pid: str, eid: str):
        return FileResponse(store.download(pid, eid), media_type="application/zip",
                            filename="project-allocation.zip")

    # ---- the job runner --------------------------------------------------

    async def run_job(pid, jid, base_number, source, base, provider, details, operation, checkpoint):
        """One generation run. This is the only place a provider is called."""
        started = time.monotonic()

        def progress(stage):
            details['elapsed_seconds'] = round(time.monotonic() - started, 2)
            store.job(jid, stage=stage, details=details)

        async def invoke_provider(schema, instruction, data):
            # Sync fixtures are still supported, but only through explicit
            # test injection.
            if inspect.iscoroutinefunction(provider.parse):
                if 'on_progress' in inspect.signature(provider.parse).parameters:
                    def streamed(stage, metadata):
                        details['stream'] = metadata
                        progress(stage)
                    return await provider.parse(schema, instruction, data, on_progress=streamed)
                return await provider.parse(schema, instruction, data)
            return await asyncio.to_thread(provider.parse, schema, instruction, data)

        async def parse(schema, instruction, data):
            from .project_types import generation_context
            context, guidance = generation_context(base.project_type, base.project_description)
            instruction = instruction + "\n" + guidance
            data = {**data, "project_context": context}
            # Budget is reserved before the call and settled from the usage
            # the provider reports, whatever happens in between.
            if provider_factory is None:
                reservation = budget.reserve(details['provider']['id'], details['provider']['model'])
            else:
                reservation = None
            provider.last_usage = None
            try:
                return await invoke_provider(schema, instruction, data)
            finally:
                budget.settle(reservation, getattr(provider, 'last_usage', None))

        def finish(status, stage, error=None, revision=None):
            details['elapsed_seconds'] = round(time.monotonic() - started, 2)
            store.finish_job(pid, jid, base_number, status, stage, details, error, revision)

        try:
            planned = (operation in ('generate', 'resume')
                       or (operation == 'repair' and checkpoint and 'plan' in checkpoint['data']))

            # Planning runs three stages, so it gets three timeouts.
            if operation in ('generate', 'resume'):
                deadline = operation_timeout * 3
            else:
                deadline = operation_timeout

            async with asyncio.timeout(deadline):
                if planned:
                    await run_planning(
                        pid=pid, source=source, base=base, provider=provider, details=details,
                        operation=operation, checkpoint=checkpoint, store=store, parse=parse,
                        progress=progress, finish=finish, timeout=operation_timeout,
                        original_path=store.original(pid))
                    return

                data = payload(source, base)

                if operation == 'audit':
                    progress('Checking saved draft')
                    audit = await parse(
                        Audit,
                        'Audit this saved division. Report omissions, unsupported descriptions, '
                        'awkward assignments, unrealistic scoring, duplicate supporting work, '
                        'missing handoff artifacts and uncertainty. Explicitly labeled necessary '
                        'supporting work is allowed; assess its rationale rather than calling all '
                        'inference unsupported. Do not rewrite it. An empty finding list is not a '
                        'guarantee of correctness.',
                        {**data, 'revision': base.model_dump()})

                    known = set()
                    for requirement in base.requirements:
                        known.add(requirement.id)
                    passages = set()
                    for passage in source.passages:
                        passages.add(passage.id)

                    for finding in audit.findings:
                        if set(finding.package_ids) - known or set(finding.passage_ids) - passages:
                            raise AnalysisError('Audit referenced unknown packages or source passages.')

                    details['audit'] = audit.model_dump()
                    finish('completed', 'Audit ready')
                    return

                if operation == 'repair':
                    progress('Repairing affected packages')
                    patch = await parse(
                        Repair,
                        'Correct only affected packages using validation errors. Return complete '
                        'replacement records for changed/new packages, removed IDs, and the '
                        'resulting dependency list and notes. Preserve all other packages.',
                        {**data, 'draft': checkpoint['data'], 'errors': checkpoint['errors']})
                    draft = apply_repair(Draft.model_validate(checkpoint['data']), patch)
                else:
                    progress('Generating one work-package draft')
                    draft = await parse(
                        Draft,
                        'Identify coherent work packages and assign one complete division. '
                        'Include source-linked deliverables and relevant shared rules and context.',
                        data)

                # Save the raw output before validating it. The saved project
                # is untouched until local checks pass.
                cid = store.checkpoint(pid, details['fingerprint'], draft.model_dump(),
                                       ['Validation pending'])
                details['checkpoint_id'] = cid

                progress('Checking source coverage and ownership')
                rev, errors = resolve(draft, source, base)
                import json
                with store.connect() as conn:
                    conn.execute('UPDATE checkpoints SET errors=? WHERE id=?',
                                 (json.dumps(errors), cid))
                details['validation_errors'] = errors

                if errors:
                    finish('failed', 'Repair draft available',
                           'Draft failed local checks. Saved project is intact; repair the checkpoint.')
                else:
                    finish('completed', 'Draft ready for review', revision=rev)

        except TimeoutError:
            if details.get('resume_available'):
                recovery = 'The completed task catalog is saved; resume verification to continue.'
                stage = 'Resume available'
            elif details.get('checkpoint_id'):
                recovery = 'The latest complete plan is saved; repair that checkpoint to continue.'
                stage = 'Repair draft available'
            else:
                recovery = 'No complete task catalog was received; retry generation to start again.'
                stage = 'Retry available'
            finish('failed', stage,
                   f"The app stopped waiting at its configured deadline "
                   f"({operation_timeout:g} seconds per stage). {recovery} "
                   "Your saved revision is unchanged.")
        except asyncio.CancelledError:
            finish('interrupted', 'Retry available', 'Operation interrupted. Saved project is intact.')
            raise
        except Exception as exc:
            if isinstance(exc, (AnalysisError, ValueError)):
                message = str(exc)
            else:
                message = 'Operation failed unexpectedly. Saved project is intact.'
            finish('failed', 'Retry available', message)
        finally:
            if hasattr(provider, 'close'):
                await provider.close()

    @app.post("/api/projects/{pid}/analysis", status_code=202)
    async def generate(pid: str, body: AnalysisRequest):
        record = store.get(pid)
        check_version(record, body.expected_revision)

        source = Source.model_validate(record['source'])
        base = Revision.model_validate(record['revision'])
        config = provider_info(body.provider)

        info = {
            "id": config['id'],
            "label": config['label'],
            "model": config['model'],
            "mock": provider_factory is not None,
        }
        if config['id'] == 'gemini':
            info['reasoning_effort'] = os.environ.get('ORGANIZER_GEMINI_REASONING_EFFORT', 'low')
            info['transport'] = 'native_stream'

        fp = planning_fingerprint(source, base, body.expected_revision, info)

        checkpoint = None
        if body.operation in ('repair', 'resume'):
            if not body.checkpoint_id:
                raise HTTPException(422, 'Select a saved draft checkpoint.')
            checkpoint = store.get_checkpoint(pid, body.checkpoint_id)
            if checkpoint['fingerprint'] != fp:
                raise Conflict(
                    'Checkpoint is outdated for this source, team, revision, provider/model, or '
                    'prompt version. Generate a new draft.')
        elif body.checkpoint_id:
            raise HTTPException(422, 'Checkpoint IDs are only valid for repair or resume.')

        access.limit('analysis:' + pid, int(os.environ.get('ORGANIZER_GENERATIONS_PER_HOUR', '5')))
        access.limit('analysis:global',
                     int(os.environ.get('ORGANIZER_GENERATIONS_PER_DAY', '100')), 86400)

        if len(tasks) >= int(os.environ.get('ORGANIZER_MAX_CONCURRENT_JOBS', '4')):
            raise HTTPException(429, 'The service is busy. Please try again shortly.')

        if provider_factory:
            provider = provider_factory()
        else:
            provider = AsyncProvider(config['id'])

        try:
            jid = store.new_job(pid, body.expected_revision)
        except Exception:
            if hasattr(provider, 'close'):
                await provider.close()
            raise

        details = {
            'provider': info,
            'operation': body.operation,
            'base_revision': body.expected_revision,
            'prompt_version': PLANNING_VERSION,
            'fingerprint': fp,
            'deadline_seconds': operation_timeout * 3 if body.operation in ('generate', 'resume') else operation_timeout,
            'stage_deadline_seconds': operation_timeout,
            'elapsed_seconds': 0,
        }
        store.job(jid, stage='Starting ' + body.operation, details=details)

        task = asyncio.create_task(run_job(
            pid, jid, body.expected_revision, source, base, provider, details, body.operation,
            checkpoint))
        tasks.add(task)
        job_tasks[jid] = task

        def done(finished):
            tasks.discard(finished)
            job_tasks.pop(jid, None)

        task.add_done_callback(done)
        return {'job_id': jid}

    @app.post('/api/projects/{pid}/jobs/{jid}/cancel')
    async def cancel(pid: str, jid: str):
        if store.cancel_job(pid, jid):
            task = job_tasks.get(jid)
            if task:
                task.cancel()
        return project(pid)

    @app.get('/api/projects/{pid}/jobs/{jid}')
    def job_status(pid: str, jid: str):
        # Polling happens every second or so, so it must not serialize the
        # whole PDF character list on the way out.
        with store.connect() as conn:
            row = conn.execute(
                'SELECT * FROM jobs WHERE project=? AND id=?', (pid, jid)).fetchone()
        if row is None:
            raise KeyError('Analysis job not found.')
        return dict(row)

    @app.get('/api/projects/{pid}/checkpoints/{cid}')
    def checkpoint(pid: str, cid: str):
        return store.get_checkpoint(pid, cid)

    # Serve the built UI from the same origin in local mode.
    dist = ROOT / "frontend" / "dist"
    if dist.is_dir():
        app.mount("/", StaticFiles(directory=dist, html=True), name="ui")

    return app
