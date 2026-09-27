"""The HTTP layer: one FastAPI app, one project per URL."""
import asyncio
import os
import uuid
from pathlib import Path

from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.responses import FileResponse, Response, JSONResponse

from .models import (Revision, Source, Requirement, SourceRange, Member, COLORS, Edit,
                     Approval, Split, Merge, ProjectRecord, Version, ExportRecord)
from .store import Store, Conflict
from .pdf import extract, PDFError, preview, export_zip
from .validation import validate, metrics

ROOT = Path(__file__).resolve().parent.parent


def create_app(data_dir=None):
    store = Store(Path(data_dir or os.environ.get("ORGANIZER_DATA_DIR", ROOT / ".data")))
    app = FastAPI(title="Project Organizer")
    app.state.store = store

    @app.exception_handler(Conflict)
    async def conflict(_, exc):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(KeyError)
    async def missing(_, exc):
        return JSONResponse({"detail": str(exc.args[0])}, status_code=404)

    @app.exception_handler(PDFError)
    async def pdf_error(_, exc):
        return JSONResponse({"detail": str(exc)}, status_code=422)

    def check_version(record, expected):
        if record["current_revision"] != expected:
            raise Conflict("Revision changed. Reload the saved project before continuing.")

    def project(pid):
        record = store.get(pid)
        revision = Revision.model_validate(record["revision"])
        source = Source.model_validate(record["source"])
        record["metrics"] = metrics(revision)
        record["validation"] = validate(revision, source, final=True)
        return record

    @app.get('/api/health')
    def health():
        return {'ok': True}

    @app.post("/api/projects", status_code=201, response_model=ProjectRecord)
    async def upload(file: UploadFile = File(...), name: str = Form("Untitled assignment")):
        data = await file.read()
        source = extract(data)

        # Start with every passage as an unassigned, needs-review requirement
        # so the organizer can work entirely by hand.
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
        pid = store.create(name.strip()[:120] or "Untitled assignment", data, source, revision)
        return project(pid)

    @app.get("/api/projects/{pid}", response_model=ProjectRecord)
    def get_project(pid: str):
        return project(pid)

    @app.get("/api/projects/{pid}/source.pdf")
    def original(pid: str):
        return FileResponse(store.original(pid), media_type="application/pdf",
                            filename="original-assignment.pdf")

    @app.get("/api/projects/{pid}/pages/{number}.png")
    def page_preview(pid: str, number: int):
        record = store.get(pid)
        if not 1 <= number <= len(record["source"]["pages"]):
            raise HTTPException(404, "Page not found.")
        return Response(preview(store.original(pid), number), media_type="image/png")

    @app.put("/api/projects/{pid}/revision", response_model=ProjectRecord)
    def edit(pid: str, edit: Edit):
        record = store.get(pid)
        check_version(record, edit.expected_revision)
        errors = validate(edit.revision, Source.model_validate(record["source"]))
        if errors:
            raise HTTPException(422, errors)
        store.save(pid, edit.expected_revision, edit.revision)
        return project(pid)

    @app.post("/api/projects/{pid}/split", response_model=ProjectRecord)
    def split(pid: str, body: Split):
        record = store.get(pid)
        check_version(record, body.expected_revision)
        rev = Revision.model_validate(record["revision"])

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

    @app.post("/api/projects/{pid}/merge", response_model=ProjectRecord)
    def merge(pid: str, body: Merge):
        record = store.get(pid)
        check_version(record, body.expected_revision)
        rev = Revision.model_validate(record["revision"])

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

    @app.post("/api/projects/{pid}/approve", response_model=ProjectRecord)
    def approve(pid: str, body: Approval):
        record = store.get(pid)
        check_version(record, body.expected_revision)
        rev = Revision.model_validate(record["revision"])

        errors = validate(rev, Source.model_validate(record["source"]), final=True)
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

    return app
