"""Shared rules must not become a second, scored submission assignment."""
import pytest
from fastapi.testclient import TestClient
from backend.allocation import allocate, totals
from backend.app import create_app
from backend.models import Revision
from backend.planning import Plan, PlanPatch, resolve, payload
from backend.validation import metrics
from backend.workload_policy import shared_only_task_errors
from .fixtures import FixtureProvider, manual_revision
from .planning_fixtures import plan
from .test_drafts import upload, start, wait


def add_rule_task(p, mixed=False):
    rule = next(c for c in p.classifications if c.category == 'shared')
    package = p.packages[0].model_copy(deep=True)
    package.id = 'submission-package'
    package.title = 'Submission assembly and reproducibility'
    task = package.tasks[0]
    task.id = 'submission-task'
    task.title = 'Prepare submission'
    task.passage_ids = rule.passage_ids[:]
    task.criteria[0].passage_ids = rule.passage_ids[:]
    task.criteria[0].text = 'Submit the required PDF and follow the common rules.'
    if mixed:
        p.packages[0].tasks.append(task)
    else:
        p.packages.append(package)
    return p


@pytest.mark.parametrize('mixed', [False, True])
def test_rule_only_task_rejected_even_inside_real_package(source, mixed):
    p = add_rule_task(plan(payload(source)), mixed)
    rev, errors = resolve(p, source, manual_revision(source), assign=False)
    assert any('submission-task: shared instructions cannot' in e for e in errors)
    with pytest.raises(ValueError, match='shared instructions cannot'):
        allocate(rev)
    # The guard reports the problem, never mutates the saved source or tasks.
    assert any(t.id == 'submission-task' for r in rev.requirements for t in r.tasks)


def test_shared_and_context_citations_do_not_make_a_rule_into_work(source):
    p = add_rule_task(plan(payload(source)))
    p.packages[-1].tasks[0].passage_ids += next(c for c in p.classifications if c.category == 'context').passage_ids
    _, errors = resolve(p, source, manual_revision(source))
    assert any('shared instructions cannot' in e for e in errors)


@pytest.mark.parametrize('origin', ['stated', 'inferred'])
def test_distinct_work_with_shared_constraints_keeps_its_effort(source, origin):
    p = plan(payload(source))
    # The actual protocol requirement remains operative evidence. Shared rules
    # can constrain this work without becoming another scored task.
    task = p.packages[0].tasks[0]
    task.origin = origin
    task.necessity = 'Necessary to produce the requested protocol.'
    task.passage_ids += next(c for c in p.classifications if c.category == 'shared').passage_ids
    rev, errors = resolve(p, source, manual_revision(source))
    assert not errors, errors
    assert sum(totals(r) for r in rev.requirements) == 10


def test_distinct_integration_deliverable_is_not_removed_by_title(data):
    import pymupdf
    from backend.pdf import extract
    doc = pymupdf.open(stream=data, filetype='pdf')
    page = doc.new_page()
    page.insert_text((40, 80), '4. Integrate both pipelines and write an end-to-end test of their combined output.')
    source = extract(doc.tobytes())
    p = plan(payload(source))
    # Same label as the reported bug, but genuine required evidence/criteria.
    package = p.packages[-1]
    package.title = 'Submission assembly and reproducibility'
    package.tasks[0].title = package.title
    rev, errors = resolve(p, source, manual_revision(source))
    assert not errors, errors
    assert next(r for r in rev.requirements if r.id == package.id).effort > 0


def test_shared_rules_zero_and_percentage_uses_current_task_scores(source):
    rev, errors = resolve(plan(payload(source)), source, manual_revision(source))
    assert not errors
    expected = metrics(rev)['workloads']
    for r in rev.requirements:
        r.effort = 999  # stale cached effort cannot distort v3 score-based shares
        if r.category != 'assignable':
            assert all(totals(r, level) == 0 for level in ['low', 'likely', 'high'])
    assert metrics(rev)['workloads'] == expected


def test_source_ranges_are_checked_not_only_passage_ids(source):
    rev, errors = resolve(plan(payload(source)), source, manual_revision(source))
    assert not errors
    task = next(r for r in rev.requirements if r.tasks).tasks[0]
    classification = next(c for c in rev.classifications if c.category == 'shared')
    task.refs = [classification.refs[0].model_copy(update={'start': 0, 'end': 5})]
    task.criteria = []
    assert shared_only_task_errors(rev)
    # Partial source coverage is not sufficient to claim ALL evidence is shared.
    classification.refs[0].end = 3
    assert not shared_only_task_errors(rev)


@pytest.mark.parametrize('repair', [True, False])
def test_upload_review_removes_duplicate_before_allocation(tmp_path, data, repair):
    class RuleDuplicateProvider(FixtureProvider):
        def parse(self, schema, instruction, body):
            result = super().parse(schema, instruction, body)
            if schema is Plan:
                return add_rule_task(result)
            if schema is PlanPatch:
                assert any('shared instructions cannot' in e for e in body['validation_errors'])
                if repair:
                    result.remove_package_ids = ['submission-package']
            return result
    provider = RuleDuplicateProvider()
    with TestClient(create_app(tmp_path, lambda: provider, auth_required=False)) as client:
        _, url = upload(client, data)
        start(client, url)
        project = wait(client, url)
        if not repair:
            assert project['jobs'][0]['status'] == 'failed'
            assert project['current_revision'] == 1
            assert provider.calls == ['Plan', 'PlanPatch', 'PlanPatch']
            assert client.post(url+'/approve', json={'expected_revision': 1}).status_code == 422
            return
        assert project['jobs'][0]['status'] == 'completed', project['jobs'][0]
        assert provider.calls == ['Plan', 'PlanPatch']
        rev = Revision.model_validate(project['revision'])
        assert not any(r.id == 'submission-package' for r in rev.requirements)
        assert len([r for r in rev.requirements if r.category == 'assignable']) == 4
        assert sum(totals(r) for r in rev.requirements) == 10
        assert [w['estimated'] for w in metrics(rev)['workloads']] == [50, 50]
        assert any(r.category == 'shared' and r.effort == 0 for r in rev.requirements)
        assert client.post(url+'/approve', json={'expected_revision': project['current_revision']}).status_code == 200
        published = client.post(url+'/publish', json={'expected_revision': project['current_revision']})
        assert published.status_code == 200, published.text
        public = client.get('/api/shared/'+published.json()['url'].split('/')[-1]).json()
        assert len([r for r in public['requirements'] if r['category'] == 'assignable']) == 4
        assert any(r['category'] == 'shared' for r in public['requirements'])
        export = client.post(url+'/exports', json={'expected_revision': project['current_revision']})
        assert export.status_code == 200, export.text
        import io
        import zipfile
        with zipfile.ZipFile(io.BytesIO(client.get(export.json()['url']).content)) as archive:
            assert 'highlighted-assignment.pdf' in archive.namelist()
            assert len([name for name in archive.namelist() if name.startswith('brief-')]) == 2


def test_sparse_review_removes_shared_task_without_changing_real_scores(source):
    from backend.semantic_review import review_schema, apply_review
    from backend.planning import apply_patch
    from .test_semantic_review import empty_review
    original = plan(payload(source))
    p = add_rule_task(original.model_copy(deep=True), mixed=True)
    schema = review_schema(source, p)
    correction = empty_review(schema)
    correction['remove_tasks'] = ['submission-task']
    repaired = apply_patch(p, apply_review(schema.model_validate(correction), source, p))
    assert repaired.packages == original.packages
    rev, errors = resolve(repaired, source, manual_revision(source))
    assert not errors, errors
    assert sum(totals(r) for r in rev.requirements) == 10
