import asyncio
import io
import json
import unicodedata
import zipfile
from copy import deepcopy
from functools import partial

import pymupdf as fitz
import pytest
from fastapi.testclient import TestClient

from backend.app import create_app as secured_create_app
create_app = partial(secured_create_app, auth_required=False)

from backend.models import Revision, Source, Estimate, ComputeFactor
from backend.planning import (Plan, PlanPatch, payload, resolve, fingerprint, apply_patch,
                               CoverageRepair, CoverageAddition, apply_coverage_repair)
from backend.planning_validation import normalize_edit
from backend.validation import validate, metrics
from backend.allocation import allocate
from backend.pdf import export_zip
from backend.ai import provider_info

from .planning_fixtures import plan, scores, patch
from .fixtures import manual_revision, FixtureProvider
from .test_drafts import upload, start, wait


def scored(source):
    rev, errors = resolve(plan(payload(source)), source, manual_revision(source))
    assert not errors, errors
    return rev


def test_plan_reports_duplicate_task_locations_and_package_id_collisions(source):
    p = plan(payload(source))
    # Same task object in two packages: the error should name the duplicate.
    p.packages[1].tasks.append(p.packages[0].tasks[0].model_copy(deep=True))
    _, errors = resolve(p, source, manual_revision(source), assign=False)
    assert any('Duplicated: ' + p.packages[0].tasks[0].id in e for e in errors)

    # A task that reuses a package ID is the nested-package mistake.
    p.packages[1].tasks[-1].id = p.packages[0].id
    _, errors = resolve(p, source, manual_revision(source), assign=False)
    assert any('collides with a package ID' in e for e in errors)


def test_required_implementation_alternatives_cannot_both_inflate_workload(source):
    p = plan(payload(source))
    # "Use Python or R" must be one required package, not two.
    for package in p.packages[:2]:
        package.alternative_group = 'implementation-choice'
    _, errors = resolve(p, source, manual_revision(source), assign=False)
    assert any('counts multiple implementations as mandatory' in e for e in errors)


def test_overlap_error_identifies_the_exact_passage(source):
    p = plan(payload(source))
    pid = p.classifications[0].passage_ids[0]
    p.classifications[1].passage_ids.append(pid)
    _, errors = resolve(p, source, manual_revision(source), assign=False)
    assert any('source classification overlaps at ' + pid in e for e in errors)


def test_score_ranges_and_totals(source):
    # low <= likely <= high, and no NaN.
    with pytest.raises(ValueError):
        Estimate(low=3, likely=2, high=4, rationale='Invalid')
    with pytest.raises(ValueError):
        Estimate(low=1, likely=float('nan'), high=4, rationale='Invalid')

    rev = scored(source)
    assert [w['estimated'] for w in metrics(rev)['workloads']] == [60, 40]

    total = 0
    for requirement in rev.requirements:
        if requirement.category == 'assignable':
            total += requirement.effort
    assert total == 10

    for load in metrics(rev)['workloads']:
        assert load['low'] <= load['estimated'] <= load['high']


@pytest.mark.parametrize('defect', ['coverage', 'unknown', 'duplicate', 'cycle', 'zero',
                                    'inferred', 'classification_task', 'criteria'])
def test_structural_failures(source, defect):
    """Each of these must produce at least one validation error."""
    p = plan(payload(source))

    if defect == 'coverage':
        p.classifications.pop()
    if defect == 'unknown':
        p.packages[0].tasks[0].passage_ids = ['unknown']
    if defect == 'duplicate':
        p.packages[1].tasks[0].id = p.packages[0].tasks[0].id
    if defect == 'cycle':
        first = p.dependencies[0]
        p.dependencies.append(first.model_copy(
            update={'source': first.target, 'target': first.source}))
    if defect == 'zero':
        p.packages[0].tasks[0].scores = scores(0)
    if defect == 'inferred':
        p.packages[0].tasks[0].origin = 'inferred'
        p.packages[0].tasks[0].necessity = ''
    if defect == 'classification_task':
        for classification in p.classifications:
            if classification.task_ids:
                classification.task_ids = []
                break
    if defect == 'criteria':
        p.packages[0].tasks[0].criteria[0].passage_ids = ['unknown']

    assert resolve(p, source, manual_revision(source))[1]


def test_optional_is_excluded_and_alternatives_rejected(source):
    rev = scored(source)
    before = metrics(rev)['workloads']

    # An unselected optional package must not move anyone's share.
    optional = next(x for x in rev.requirements if x.tasks).model_copy(deep=True)
    optional.id = 'bonus'
    optional.tasks[0].id = 'bonus-task'
    optional.scope = 'optional'
    optional.selected = False
    optional.owner = None
    rev.requirements.append(optional)
    rev = allocate(rev)
    assert metrics(rev)['workloads'] == before

    # Selecting it still must not move the required shares.
    optional = next(x for x in rev.requirements if x.id == 'bonus')
    optional.selected = True
    rev = allocate(rev)
    assert [w['estimated'] for w in metrics(rev)['workloads']] == \
        [w['estimated'] for w in before]

    optional_points = 0
    for load in metrics(rev)['workloads']:
        optional_points += load['optional_points']
    assert optional_points == optional.effort

    # Two selected alternatives in one group is a contradiction.
    optional = next(x for x in rev.requirements if x.id == 'bonus')
    optional.alternative_group = 'scratch'
    other = optional.model_copy(deep=True)
    other.id = 'bonus2'
    other.tasks[0].id = 'bonus2-task'
    rev.requirements.append(other)
    assert any('alternative' in e for e in validate(rev, source))


def test_fixed_scores_locks_determinism_and_infeasible(source):
    rev = scored(source)
    before = [t.scores for x in rev.requirements for t in x.tasks]

    # Same input, same output. No randomness anywhere in the allocator.
    assert allocate(rev) == allocate(rev)

    # Lock everything to one member: the shares cannot be met, but the
    # allocator must say so instead of quietly reassigning.
    for requirement in rev.requirements:
        if requirement.tasks:
            requirement.owner = 'm1'
            requirement.owner_locked = True
    result = allocate(rev)
    assert not result.allocation['within_tolerance']
    for requirement in result.requirements:
        if requirement.tasks:
            assert requirement.owner == 'm1'
    assert [t.scores for x in result.requirements for t in x.tasks] == before

    # A locked owner with a zero share is an error, not a silent skip.
    result.members[0].target = 0
    result.members[1].target = 100
    with pytest.raises(ValueError, match='locked'):
        allocate(result)


def test_beam_fallback_is_deterministic(source):
    rev = scored(source)
    template = next(x for x in rev.requirements if x.tasks)

    # 17 packages with 2 members is 2^17 assignments, past the exhaustive
    # limit, so this exercises the beam search.
    rev.requirements = [
        template.model_copy(update={'id': f'p{i:02}', 'owner': None}) for i in range(17)]
    rev.dependencies = []

    a = allocate(rev)
    b = allocate(rev)
    assert a == b
    assert not a.allocation['optimal']
    assert 'beam' in a.allocation['method']


def test_meaning_edits_stale_scores_owner_edits_do_not(source):
    rev = scored(source)

    # Changing only the owner is not a meaning change.
    other = rev.model_copy(deep=True)
    task = next(x for x in other.requirements if x.tasks)
    if task.owner == 'm1':
        task.owner = 'm2'
    else:
        task.owner = 'm1'
    edited = normalize_edit(rev, other)
    assert not edited.planning_check_stale
    assert not task.estimate_stale

    # Changing what the task asks for is.
    other = rev.model_copy(deep=True)
    task = next(x for x in other.requirements if x.tasks)
    task.tasks[0].criteria[0].text += ' More scope.'
    edited = normalize_edit(rev, other)
    assert edited.planning_check_stale
    assert task.estimate_stale
    assert any('stale' in e for e in validate(edited, source, final=True))


def test_compute_counts_are_separate_and_unknowns_visible(source):
    rev = scored(source)
    task = next(x.tasks[0] for x in rev.requirements if x.tasks)

    task.compute.factors = [
        ComputeFactor(label='configs', value=40),
        ComputeFactor(label='trees', value=100),
        ComputeFactor(label='depth regimes', value=2),
    ]
    # Compute is a separate axis from effort points, not a multiplier on them.
    assert task.compute.count() == 8000
    assert task.scores.total() == 3

    # One unknown factor makes the whole product unknown, not guessed.
    task.compute.factors[0].value = None
    assert task.compute.count() is None


def test_large_estimate_adds_explainable_review_issue(source):
    p = plan(payload(source))
    p.packages[0].tasks[0].scores.implementation.high = 20

    rev, errors = resolve(p, source, manual_revision(source))
    assert not errors

    flagged = [i for i in rev.planning_issues if i.kind == 'estimate' and i.refs and i.task_ids]
    assert flagged
    assert any('decomposition' in e for e in validate(rev, source, final=True))


def test_fingerprint_covers_scope_team_and_versions(source):
    rev = scored(source)
    info = {'id': 'openai', 'model': 'gpt-6-luna'}
    first = fingerprint(source, rev, 2, info)

    rev.requirements[0].selected = False
    assert fingerprint(source, rev, 2, info) != first
    assert fingerprint(source, rev, 3, info) != fingerprint(source, rev, 2, info)


def test_stage_two_failure_resume_only_calls_verification(tmp_path, data):
    class Once(FixtureProvider):
        async def parse(self, schema, instruction, payload):
            # Fail verification exactly once.
            if schema is PlanPatch and not hasattr(self, 'failed'):
                self.failed = True
                from backend.ai import AnalysisError
                raise AnalysisError('Service unavailable')
            return super().parse(schema, instruction, payload)

    provider = Once()
    with TestClient(create_app(tmp_path, lambda: provider)) as client:
        _, url = upload(client, data)
        start(client, url)
        project = wait(client, url)

        # Stage one survived: the catalog is saved, the revision is not.
        assert project['current_revision'] == 1
        details = json.loads(project['jobs'][0]['details'])
        cid = details['checkpoint_id']
        assert details['resume_available']

    with TestClient(create_app(tmp_path, lambda: provider)) as client:
        start(client, url, operation='resume', checkpoint_id=cid)
        project = wait(client, url)
        assert project['current_revision'] == 2
        assert project['approved_revision'] is None

        # Resume replays verification only, not the catalog call.
        assert provider.calls == ['Plan', 'PlanPatch']

        # And a checkpoint cannot be resumed twice.
        again = client.post(url + '/analysis', json={
            'expected_revision': 2, 'operation': 'resume', 'checkpoint_id': cid})
        assert again.status_code == 409


def test_second_stage_timeout_keeps_first_checkpoint(tmp_path, data):
    class Timeout(FixtureProvider):
        async def parse(self, schema, instruction, payload):
            if schema is PlanPatch:
                await asyncio.sleep(10)
            return super().parse(schema, instruction, payload)

    with TestClient(create_app(tmp_path, Timeout, operation_timeout=.08)) as client:
        _, url = upload(client, data)
        start(client, url)
        project = wait(client, url)

        details = json.loads(project['jobs'][0]['details'])
        assert details['resume_available']
        assert details['checkpoint_id']

        # Nothing was applied, and the error says so plainly.
        assert project['current_revision'] == 1
        assert 'deadline' in project['jobs'][0]['error']
        assert details['deadline_seconds'] == .24


def test_configured_deadline_applies_to_production_job_path(tmp_path, data, monkeypatch):
    monkeypatch.setenv('ORGANIZER_REQUEST_TIMEOUT_SECONDS', '.06')

    class Slow(FixtureProvider):
        async def parse(self, *args, **kwargs):
            await asyncio.sleep(5)

    with TestClient(create_app(tmp_path, Slow)) as client:
        _, url = upload(client, data)
        start(client, url)
        project = wait(client, url)

        details = json.loads(project['jobs'][0]['details'])
        assert details['stage_deadline_seconds'] == .06
        assert details['deadline_seconds'] == .18
        assert project['current_revision'] == 1
        assert not details.get('checkpoint_id')
        assert 'retry generation' in project['jobs'][0]['error']


def test_stage_progress_is_reset_but_retained_in_stage_history(tmp_path, data):
    class StreamThenTimeout(FixtureProvider):
        async def parse(self, schema, instruction, payload, on_progress=None):
            if schema is PlanPatch:
                await asyncio.sleep(5)
            on_progress('Receiving OpenAI response',
                        {'received_characters': 123, 'first_text_seconds': .1})
            return super().parse(schema, instruction, payload)

    with TestClient(create_app(tmp_path, StreamThenTimeout, operation_timeout=.08)) as client:
        _, url = upload(client, data)
        start(client, url)
        project = wait(client, url)

        details = json.loads(project['jobs'][0]['details'])
        # The live stream field is cleared for the next stage, but stage one
        # keeps what it saw.
        assert 'stream' not in details
        assert details['stages'][0]['stream']['received_characters'] == 123
        assert details['resume_available']
        assert details['checkpoint_id']


def test_rebalance_preview_conflict_and_approval_invalidation(tmp_path, data):
    with TestClient(create_app(tmp_path, FixtureProvider)) as client:
        _, url = upload(client, data)
        start(client, url)
        project = wait(client, url)
        original = deepcopy(project['revision'])

        # A preview changes nothing.
        preview = client.post(url + '/rebalance', json={'expected_revision': 2}).json()
        assert preview['base_revision'] == 2
        assert client.get(url).json()['revision'] == original

        # Re-saving the identical revision still moves the number, so an
        # expected_revision of 2 is now stale.
        client.put(url + '/revision', json={'expected_revision': 2, 'revision': original})
        assert client.post(url + '/rebalance',
                           json={'expected_revision': 2, 'apply': True}).status_code == 409

        result = client.post(url + '/rebalance', json={'expected_revision': 3, 'apply': True})
        assert result.status_code == 200, result.text
        assert result.json()['current_revision'] == 4
        assert result.json()['approved_revision'] is None


def test_both_requests_are_team_blind_and_usage_is_recorded(tmp_path, data):
    class Usage(FixtureProvider):
        def parse(self, schema, instruction, payload):
            # The model never sees the team, so it cannot tailor scores to
            # hit the target shares.
            for key in ('members', 'team', 'targets'):
                assert key not in payload
            self.last_usage = {'input_tokens': 100, 'output_tokens': 50}
            return super().parse(schema, instruction, payload)

    with TestClient(create_app(tmp_path, Usage)) as client:
        _, url = upload(client, data)
        start(client, url)
        project = wait(client, url)

        details = json.loads(project['jobs'][0]['details'])
        assert [x['usage']['input_tokens'] for x in details['stages']] == [100, 100]
        assert len(details['checkpoint_ids']) == 3
        assert project['revision']['format_version'] == 3


def test_v3_brief_contains_only_source_while_manifest_preserves_analysis(tmp_path, source, data):
    rev = scored(source)
    task = next(x.tasks[0] for x in rev.requirements if x.tasks)
    task.origin = 'inferred'
    task.necessity = 'Necessary shared setup supporting the required analysis.'

    original = tmp_path / 'source.pdf'
    original.write_bytes(data)

    archive = zipfile.ZipFile(io.BytesIO(export_zip(original, source, rev, 2)))
    manifest = json.loads(archive.read('source-manifest.json'))

    # The manifest is the audit trail: it keeps the reasoning.
    assert manifest['format_version'] == 3
    assert manifest['planning']['rubric_version']
    assert any(x['tasks'] for x in manifest['requirements'])
    assert any(t['necessity'] == task.necessity
               for r in manifest['requirements'] for t in r['tasks'])

    # The member brief is for the member: no planner reasoning in it.
    texts = []
    for member in rev.members:
        pdf = fitz.open(stream=archive.read(f'brief-{member.id}.pdf'), filetype='pdf')
        texts.append(''.join(page.get_text() for page in pdf))
        for page in pdf:
            for block in page.get_text('blocks'):
                assert block[0] >= 0 and block[1] >= 0
                assert block[2] <= page.rect.width + 1
                assert block[3] <= page.rect.height + 1

    text = unicodedata.normalize('NFKC', ''.join(texts))
    assert 'Planning inference' not in text
    assert 'relative points' not in text
    assert 'Handoff' not in text
    assert task.necessity not in text
    assert 'Assigned source passages' in text
    assert 'Source page' in text


def test_v3_boundary_split_and_merge_preserves_scores(tmp_path, data):
    with TestClient(create_app(tmp_path, FixtureProvider)) as client:
        _, url = upload(client, data)
        start(client, url)
        project = wait(client, url)

        scores_before = [r['effort'] for r in project['revision']['requirements'] if r['tasks']]

        record = project['revision']['classifications'][0]
        ref = record['refs'][0]
        passage = next(x for x in project['source']['passages'] if x['id'] == ref['passage_id'])

        response = client.post(url + '/split', json={
            'expected_revision': 2,
            'requirement_id': record['id'],
            'ref_index': 0,
            'offset': passage['words'][1]['start'],
            'confirm_independent': True,
        })
        assert response.status_code == 200, response.text
        project = response.json()

        # Splitting the source must not change what the work is worth.
        records = project['revision']['classifications']
        assert [r['effort'] for r in project['revision']['requirements'] if r['tasks']] == \
            scores_before

        response = client.post(url + '/merge', json={
            'expected_revision': 3,
            'requirement_ids': [records[0]['id'], records[1]['id']],
        })
        assert response.status_code == 200, response.text
        assert response.json()['revision']['planning_check_stale']


def test_task_dependencies_are_resolved_without_rewriting_scores(source):
    p = plan(payload(source))
    before = p.model_dump()

    task_to_package = {}
    for package in p.packages:
        for task in package.tasks:
            task_to_package[task.id] = package.id

    # Point an edge at tasks instead of packages, the way a model often does.
    original = p.dependencies[0]
    for field in ('source', 'target'):
        package = next(x for x in p.packages if x.id == getattr(original, field))
        setattr(original, field, package.tasks[0].id)

    rev, errors = resolve(p, source, manual_revision(source))
    assert not errors, errors

    assert rev.dependencies[0].source == task_to_package[original.source]
    assert rev.dependencies[0].target == task_to_package[original.target]
    assert 'Resolved task dependency IDs' in rev.notes[0]

    assert [t.scores.model_dump() for x in rev.requirements for t in x.tasks] == \
        [t['scores'] for x in before['packages'] for t in x['tasks']]


def test_dependency_id_collision_and_internal_cycle_are_rejected(source):
    # A task ID that matches a package ID is ambiguous as an endpoint.
    p = plan(payload(source))
    p.packages[1].tasks[0].id = p.packages[0].id
    assert any('ambiguous' in e for e in resolve(p, source, manual_revision(source))[1])

    # Two tasks in the same package that depend on each other are a cycle.
    p = plan(payload(source))
    a = p.packages[0].tasks[0]
    b = p.packages[1].tasks[0]
    p.packages[0].tasks.append(b)
    p.packages.pop(1)
    edge = p.dependencies[0].model_copy(update={'source': a.id, 'target': b.id})
    p.dependencies = [edge, edge.model_copy(update={'source': b.id, 'target': a.id})]
    assert any('cycle' in e for e in resolve(p, source, manual_revision(source))[1])


def test_coverage_repair_cannot_rewrite_work_or_reclassify_covered_passages(source):
    p = plan(payload(source))
    pid = p.classifications[0].passage_ids.pop()

    # Keep a second source ref in the classification for a parseable fixture.
    p.classifications[0].passage_ids = p.classifications[-1].passage_ids[:]
    before = p.model_dump()

    patch = CoverageRepair(
        additions=[CoverageAddition(
            classification_id=p.classifications[0].id, passage_ids=[pid])],
        summary='Restored omitted source fragment')
    result = apply_coverage_repair(p, patch, {pid})

    # Only coverage moves. Work, edges and issues are untouched.
    assert result.packages == p.packages
    assert result.dependencies == p.dependencies
    assert result.issues == p.issues
    assert p.model_dump() == before

    # A passage that was not missing cannot be "added".
    with pytest.raises(ValueError, match='uncovered'):
        apply_coverage_repair(p, patch, set())

    patch.additions.append(patch.additions[0])
    with pytest.raises(ValueError, match='once'):
        apply_coverage_repair(p, patch, {pid})


def test_app_coverage_only_repair_is_narrow(tmp_path, data):
    class Narrow(FixtureProvider):
        def parse(self, schema, instruction, payload):
            # A coverage-only repair must not be sent the whole plan.
            assert schema is CoverageRepair
            assert 'plan' not in payload
            self.calls.append(schema.__name__)
            return CoverageRepair(
                additions=[CoverageAddition(
                    classification_id=payload['classifications'][0]['id'],
                    passage_ids=payload['missing_passage_ids'])],
                summary='Restored fragment')

    provider = Narrow()
    with TestClient(create_app(tmp_path, lambda: provider)) as client:
        project, url = upload(client, data)
        source = Source.model_validate(project['source'])
        base = Revision.model_validate(project['revision'])

        inputs = payload(source)
        inputs['visual_review_pages'] = sorted({f['page'] for f in inputs['layout_findings']})
        draft = plan(inputs)
        missing = draft.classifications[0].passage_ids.pop()

        # Combine the first classification with a context passage, keeping
        # coverage unique.
        draft.classifications[0].passage_ids = draft.classifications[-1].passage_ids
        draft.classifications.pop()

        info = provider_info('openai')
        record = {'id': info['id'], 'label': info['label'], 'model': info['model'], 'mock': True}
        fp = fingerprint(source, base, 1, record)
        cid = client.app.state.store.checkpoint(
            project['id'], fp,
            {'stage': 2, 'plan': draft.model_dump(), 'verification_summary': 'Previous full check'},
            ['Unclassified source text in ' + missing + '.'])

        start(client, url, operation='repair', checkpoint_id=cid)
        project = wait(client, url)

        assert project['current_revision'] == 2, project['jobs'][0]
        assert provider.calls == ['CoverageRepair']
        assert project['revision']['notes'][-2] == 'Prior planning check: Previous full check'
