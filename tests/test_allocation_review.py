import json

import pymupdf as fitz
import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.pdf import extract
from backend.source_context import visual_pages
from backend.layout import source_layout, layout_review_errors, reviewed_layout
from backend.models import RecordedVisualAssessment, PlanningIssue, issue_blocks
from backend.planning import Plan, PlanPatch, Issue
from tests.fixtures import assignment_pdf, manual_revision, FixtureProvider
from tests.planning_fixtures import plan, patch
from tests.test_drafts import upload, start, wait


def table_pdf():
    """The normal fixture, plus two bits of text that look like a table."""
    doc = fitz.open(stream=assignment_pdf(), filetype='pdf')
    doc[0].insert_text((46, 610), 'Example function(', fontsize=11)
    doc[0].insert_text((330, 610), 'Illustrative API syntax', fontsize=11)
    return doc.tobytes()


def test_table_only_pdf_is_sent_for_visual_review(tmp_path):
    data = table_pdf()
    source = extract(data)
    path = tmp_path / 'source.pdf'
    path.write_bytes(data)

    # No raster images at all: the "table" is just text placed at two x
    # positions. The layout detector should still notice it.
    assert not any(p.get_images() for p in fitz.open(path))

    findings = source_layout(source)['findings']
    assert any(f['kind'] == 'code_boundary' for f in findings)

    # And because it might be misread, page 1 gets attached as an image for
    # the model to look at.
    images = visual_pages(source, path)
    assert [p['page'] for p in images] == [1]
    assert images[0]['data_url'].startswith('data:image/png;base64,')


@pytest.mark.parametrize('outcome,blocked', [('clear', False), ('advisory', False), ('blocking', True)])
def test_visual_assessment_is_finding_page_and_source_bound(outcome, blocked):
    source = extract(table_pdf())
    rev = manual_revision(source)
    finding = next(f for f in source_layout(source)['findings'] if f['kind'] == 'code_boundary')

    assessment = RecordedVisualAssessment(
        finding_id=finding['id'],
        page=1,
        source_sha256=source.sha256,
        outcome=outcome,
        observation='Original shows a clipped example; adjacent requirement is readable.',
    )
    rev.visual_assessments = [assessment]

    assert bool(layout_review_errors(rev, source)) == blocked
    reviewed = reviewed_layout(rev, source)
    assert reviewed['findings'][-1]['automatic_review']['outcome'] == outcome

    # An assessment is only valid for the finding, page and document it was
    # written about. Change any of the three and it stops counting.
    for field, value in [('source_sha256', 'other-document'), ('page', 2), ('finding_id', 'other-finding')]:
        rev.visual_assessments = [assessment.model_copy(update={field: value})]
        assert layout_review_errors(rev, source)

    rev.visual_assessments = [assessment, assessment]
    assert layout_review_errors(rev, source)


def test_advisory_requires_explicit_impact_reason_and_preserves_legacy_blockers():
    issue = PlanningIssue(
        id='protocol',
        kind='scope',
        severity='review',
        message='Clarify the evaluation convention.',
    )
    assert issue_blocks(issue)

    # An old-style issue with no allocation impact at all still blocks: that
    # is the safe default.
    issue.allocation_impact = 'advisory'
    assert issue_blocks(issue)

    issue.impact_reason = (
        'The comparison task and its owner are known regardless of the execution convention.')
    assert not issue_blocks(issue)

    # Severity alone can override the advisory decision.
    issue.severity = 'blocking'
    assert issue_blocks(issue)

    issue.severity = 'info'
    issue.allocation_impact = 'blocking'
    assert issue_blocks(issue)


class ReviewedTables(FixtureProvider):
    outcome = 'advisory'

    def parse(self, schema, instruction, data):
        result = super().parse(schema, instruction, data)
        if schema in (Plan, PlanPatch):
            for review in result.visual_reviews:
                for assessment in review.finding_assessments:
                    assessment.outcome = self.outcome
                    if self.outcome == 'advisory':
                        assessment.observation = (
                            'Visible API example is clipped, but the adjacent named task and '
                            'its boundary are readable.')
                    else:
                        assessment.observation = (
                            'Required task boundary is unreadable; ownership scope cannot be '
                            'established.')
            result.issues = [Issue(
                id='protocol',
                kind='scope',
                severity='review',
                message='Confirm the execution convention before experiments.',
                task_ids=[],
                passage_ids=[],
                allocation_impact='advisory',
                impact_reason='Same task, evidence and ownership regardless of the convention.',
            )]
        return result


def test_generation_auto_checks_table_and_allows_advisory_without_manual_resolution(tmp_path):
    with TestClient(create_app(tmp_path, ReviewedTables, auth_required=False)) as client:
        _, url = upload(client, table_pdf())
        start(client, url)
        project = wait(client, url)

        assert project['jobs'][0]['status'] == 'completed', project['jobs'][0]
        assert project['current_revision'] == 2
        assert not project['metrics']['unresolved']

        # An advisory finding does not need a human to tick anything off.
        assert not project['validation']
        assert not project['revision']['review_decisions']
        assert project['revision']['planning_issues'][0]['resolution'] == ''

        before = project['revision']['requirements']
        assert any(f.get('automatic_review') for f in project['layout']['findings'])

        approved = client.post(url + '/approve', json={'expected_revision': 2, 'acknowledge_imbalance': True})
        assert approved.status_code == 200, approved.text
        assert approved.json()['revision']['requirements'] == before


def test_unreadable_allocation_boundary_still_blocks_approval(tmp_path):
    class Blocked(ReviewedTables):
        outcome = 'blocking'

    with TestClient(create_app(tmp_path, Blocked, auth_required=False)) as client:
        _, url = upload(client, table_pdf())
        start(client, url)
        project = wait(client, url)
        assert project['jobs'][0]['status'] == 'completed'

        response = client.post(url + '/approve', json={'expected_revision': 2, 'acknowledge_imbalance': True})
        assert response.status_code == 422
        assert 'ownership scope cannot be established' in response.text


def test_missing_visual_finding_checks_are_sent_to_verification(tmp_path):
    class Missing(ReviewedTables):
        def parse(self, schema, instruction, data):
            if schema is Plan:
                result = super().parse(schema, instruction, data)
                for review in result.visual_reviews:
                    review.finding_assessments = []
                return result
            if schema is PlanPatch:
                # The first pass skipped the findings, so the repair pass has
                # to be told about them explicitly.
                assert any('assess this layout finding explicitly' in e
                           for e in data['validation_errors'])
                self.calls.append('PlanPatch')
                return patch(plan(data))
            return super().parse(schema, instruction, data)

    with TestClient(create_app(tmp_path, Missing, auth_required=False)) as client:
        _, url = upload(client, table_pdf())
        start(client, url)
        project = wait(client, url)
        assert project['jobs'][0]['status'] == 'completed', project['jobs'][0]
        assert project['revision']['visual_assessments']
