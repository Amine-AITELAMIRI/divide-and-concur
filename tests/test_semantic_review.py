import copy
import json

import pytest

from backend.semantic_plan import (schema_for, convert, request_data, compact_request,
                                   registry)
from backend.semantic_review import review_schema, apply_review, snapshot
from backend.planning import apply_patch, payload, resolve
from tests.test_semantic_plan import response_for
from tests.fixtures import manual_revision


def empty_review(schema):
    """A review response that changes nothing."""
    visual_fields = schema.model_fields['visual_reviews'].annotation.model_fields
    visual = {}
    for field in visual_fields.values():
        visual[field.alias] = None
    return dict(
        wording_reviews={},
        task_updates=[],
        package_updates=[],
        add_packages=[],
        add_tasks=[],
        move_tasks=[],
        remove_tasks=[],
        remove_packages=[],
        category_updates=[],
        visual_reviews=visual,
        issues=None,
        assumptions=None,
        summary='Independently checked; no corrections.')


def setup(source):
    plan = convert(schema_for(source).model_validate(response_for(source)), source)
    schema = review_schema(source, plan)
    return plan, schema, empty_review(schema)


def update_task(schema, tid, **changes):
    from typing import get_args
    kind = get_args(schema.model_fields['task_updates'].annotation)[0]
    base = {}
    for name in kind.model_fields:
        base[name] = None
    base['task_id'] = tid
    return {**base, **changes}


def update_group(pid, **changes):
    base = dict(
        package_id=pid,
        title=None,
        description=None,
        options=None,
        prerequisites=None,
        completion_explanation=None,
    )
    return base | changes


def test_noop_review_preserves_entire_plan_and_short_output(source):
    p, s, d = setup(source)
    before = p.model_dump_json()

    assert apply_patch(p, apply_review(s.model_validate(d), source, p)) == p
    assert p.model_dump_json() == before

    # The whole point of the sparse review: the request is much smaller than
    # the full snapshot.
    assert len(json.dumps(d)) < len(json.dumps(snapshot(p, source))) / 3


def test_precise_criterion_edit_keeps_scores_ids_sources_and_other_tasks(source):
    p, s, d = setup(source)
    task = p.packages[0].tasks[0]

    criteria = snapshot(p, source)['packages'][0]['tasks'][0]['criteria']
    criteria[0]['text'] = 'Clarified acceptance wording.'
    d['task_updates'] = [update_task(s, task.id, criteria=criteria)]

    result = apply_patch(p, apply_review(s.model_validate(d), source, p))

    expected = p.model_copy(deep=True)
    expected.packages[0].tasks[0].criteria[0].text = 'Clarified acceptance wording.'
    assert result == expected


@pytest.mark.parametrize('defect', ['unknown_task', 'duplicate_update', 'remove_and_edit',
                                    'dangling_group', 'empty_task', 'duplicate_title',
                                    'swapped_titles'])
def test_invalid_edits_are_atomic(source, defect):
    """A rejected edit must leave the plan byte-identical."""
    p, s, d = setup(source)
    before = p.model_dump_json()
    tid = p.packages[0].tasks[0].id

    if defect == 'unknown_task':
        d['task_updates'] = [update_task(s, 'invented', title='Invalid')]
    elif defect == 'duplicate_update':
        d['task_updates'] = [update_task(s, tid, title='New')] * 2
    elif defect == 'remove_and_edit':
        d['remove_tasks'] = [tid]
        d['task_updates'] = [update_task(s, tid, title='New')]
    elif defect == 'dangling_group':
        d['remove_packages'] = [p.packages[0].id]
    elif defect == 'empty_task':
        d['task_updates'] = [update_task(s, tid, sources=[])]
    elif defect == 'duplicate_title':
        d['package_updates'] = [update_group(p.packages[0].id, title=p.packages[1].title)]
    else:
        d['package_updates'] = [
            update_group(p.packages[0].id, title=p.packages[1].title),
            update_group(p.packages[1].id, title=p.packages[0].title),
        ]

    with pytest.raises(ValueError):
        apply_review(s.model_validate(d), source, p)
    assert p.model_dump_json() == before


def test_removal_retains_remaining_ids_and_missing_work_still_fails(source):
    p, s, d = setup(source)
    # Last group is a sink. No invented link cleanup or renumbering is needed.
    d['remove_packages'] = [p.packages[-1].id]

    result = apply_patch(p, apply_review(s.model_validate(d), source, p))
    assert result.packages == p.packages[:-1]
    assert resolve(result, source, manual_revision(source))[1]


def test_new_groups_get_code_ids_and_rename_updates_existing_links(source):
    p, s, d = setup(source)

    d['package_updates'] = [update_group(p.packages[0].id, title='Revised protocol')]
    extra = copy.deepcopy(snapshot(p, source)['packages'][0])
    extra.update(title='Optional extension', scope='optional', prerequisites=[])
    d['add_packages'] = [extra]

    result = apply_patch(p, apply_review(s.model_validate(d), source, p))

    # Existing IDs survive a rename; the new group gets an ID from code.
    assert [q.id for q in result.packages[:-1]] == [q.id for q in p.packages]
    assert result.dependencies == p.dependencies

    task_ids = set()
    task_count = 0
    for package in result.packages:
        for task in package.tasks:
            task_ids.add(task.id)
            task_count += 1
    assert len(task_ids) == task_count

    existing = set()
    for package in p.packages:
        existing.add(package.id)
    assert result.packages[-1].id not in existing


def test_source_encoding_is_lossless_including_repeated_occurrences_and_images(source):
    original = request_data(payload(source), source)
    original['_page_images'] = [{'page': 1, 'data_url': 'fixture-image'}]

    compact = compact_request(original, source)
    restored = []
    for block in compact['source_blocks']:
        assert block['label'] == registry(source)[0][block['source']]
        for line in block['lines']:
            row = {**compact['source_defaults'], **dict(zip(compact['source_columns'], line))}
            row['section_role'] = block['role']
            row.update(block.get('line_overrides', {}).get(str(row['id']), {}))
            row['page'] = block['page']
            row['unit_id'] = block['source']
            restored.append(row)

    by_id = {}
    for passage in restored:
        by_id[passage['id']] = passage
    assert [by_id[i] for i in compact['source_order']] == original['passages']

    # The images are passed by reference, not copied or shortened.
    assert compact['_page_images'] is original['_page_images']
    assert compact['geometric_rows'] == original['geometric_rows']
    assert compact['layout_findings'] == original['layout_findings']
    assert len(json.dumps(compact)) < len(json.dumps(original))


def test_replacing_a_task_generates_new_identity_and_rebinds_citations(source):
    p, s, d = setup(source)
    old = p.packages[0].tasks[0]

    d['remove_tasks'] = [old.id]
    d['add_tasks'] = [{
        'package_id': p.packages[0].id,
        'task': snapshot(p, source)['packages'][0]['tasks'][0],
    }]

    result = apply_patch(p, apply_review(s.model_validate(d), source, p))
    new = result.packages[0].tasks[0]

    # Same evidence, new identity, and the classifications follow it.
    assert new.id != old.id
    assert new.passage_ids == old.passage_ids
    assert not any(old.id in c.task_ids for c in result.classifications)
    assert any(new.id in c.task_ids for c in result.classifications)
    assert not resolve(result, source, manual_revision(source))[1]


def test_visual_confirmation_keeps_evidence_and_updates_only_selected_page(source):
    raw = response_for(source)
    findings = payload(source)['layout_findings']
    pages = sorted({f['page'] for f in findings})

    raw['visual_reviews'] = {}
    for n in pages:
        assessments = {}
        for finding in findings:
            if finding['page'] == n:
                assessments[finding['id']] = dict(
                    outcome='clear', observation='Original relationships readable')
        raw['visual_reviews'][str(n)] = dict(
            observation='Original checked',
            needs_review=False,
            finding_assessments=assessments)

    p = convert(schema_for(source, pages).model_validate(raw), source)
    s = review_schema(source, p, pages)
    d = empty_review(s)

    assert apply_patch(p, apply_review(s.model_validate(d), source, p)) == p

    # Touching one page must not disturb the others.
    page = str(pages[0])
    value = copy.deepcopy(raw['visual_reviews'][page])
    value['observation'] = 'Rechecked original table alignment.'
    d['visual_reviews'][page] = value

    result = apply_patch(p, apply_review(s.model_validate(d), source, p))
    assert result.packages == p.packages
    assert result.visual_reviews[0].observation == value['observation']

    # Omitting a page from the review is an error, not a silent clear.
    d['visual_reviews'].pop(page)
    with pytest.raises(ValueError):
        s.model_validate(d)


@pytest.mark.parametrize('category', ['academic', 'research', 'shared_project', 'sample'])
def test_compaction_preserves_every_source_field_for_document_types(category):
    from pathlib import Path
    from backend.pdf import extract
    from tests.category_fixtures import category_pdf
    pdf = ((Path(__file__).resolve().parents[1] / 'frontend/public/samples/midnight-shuttle.pdf').read_bytes()
           if category == 'sample' else category_pdf(category))
    source = extract(pdf)
    original = request_data(payload(source), source)
    # Mixed extraction metadata must survive, even within the same source block.
    original['passages'][0].update(source_kind='ocr', unreliable=True, section_role='background')
    original['passages'][1].update(source_kind='visual')
    original['_page_images'] = [{'page': 1, 'data_url': 'unchanged-image'}]
    before = copy.deepcopy(original)
    compact = compact_request(original, source)
    restored = {}
    for block in compact['source_blocks']:
        for line in block['lines']:
            row = {**compact['source_defaults'], **dict(zip(compact['source_columns'], line)),
                   'page': block['page'], 'unit_id': block['source'], 'section_role': block['role']}
            row.update(block.get('line_overrides', {}).get(str(row['id']), {}))
            restored[row['id']] = row
    assert [restored[i] for i in compact['source_order']] == original['passages']
    assert original == before
    for key in ('geometric_rows', 'layout_findings', 'extraction_warnings', '_page_images'):
        assert compact[key] == original[key]


def test_shared_work_policy_is_sent_once_without_removing_review_rules():
    from backend.planning import SYSTEM, SHARED_WORK_INSTRUCTION
    from backend.semantic_plan import INSTRUCTION as GENERATION
    from backend.semantic_review import INSTRUCTION as REVIEW
    for instruction in (GENERATION, REVIEW):
        assert (SYSTEM + instruction).count(SHARED_WORK_INSTRUCTION) == 1
    assert 'ENTIRE assignment' in REVIEW
    assert 'every attached original page' in REVIEW
    assert 'Every question needs an explicit decision' in REVIEW
