import copy

import pytest

from backend.planning import apply_patch, resolve
from backend.semantic_plan import convert, registry
from backend.semantic_review import apply_review, review_schema
from tests.fixtures import manual_revision
from tests.test_semantic_plan import response_for
from tests.test_semantic_review import empty_review


@pytest.mark.parametrize('category,scope', [('optional','required'),('required','optional')])
def test_scope_mismatch_retains_existing_evidence_and_still_blocks(source,category,scope):
    raw=response_for(source)
    task=raw['packages'][0]['tasks'][0]
    raw['packages'][0]['scope']=scope
    selectors,blocks=registry(source)
    block=next(u for u in blocks if selectors[task['sources'][0]] in u['passage_ids'])
    key=str(selectors.index(block['id']))
    raw['source_categories'][key]=category
    plan=convert(raw,source)
    classification=next(c for c in plan.classifications if c.passage_ids==block['passage_ids'])
    assert classification.category==category  # No automatic scope reassignment.
    assert classification.task_ids==[plan.packages[0].tasks[0].id]
    errors=resolve(plan,source,manual_revision(source))[1]
    assert any(f'{classification.id}: source is classified {category}' in e and plan.packages[0].id in e for e in errors)
    assert not any(f'{classification.id}: work classification has no accountable task' in e for e in errors)


def test_review_can_correct_choice_category_without_rewriting_task_or_effort(source):
    raw=response_for(source)
    key=next(k for k,v in raw['source_categories'].items() if v=='required')
    raw['source_categories'][key]='optional'
    plan=convert(raw,source)
    schema=review_schema(source,plan)
    edit=empty_review(schema)
    edit['category_updates']=[dict(source=int(key),category='required')]
    revised=apply_patch(plan,apply_review(schema.model_validate(edit),source,plan))
    assert revised.packages==plan.packages
    assert revised.dependencies==plan.dependencies
    assert not resolve(revised,source,manual_revision(source))[1]


def test_matching_scope_evidence_wins_over_incidental_cross_scope_citation(source):
    raw=response_for(source)
    bonus=copy.deepcopy(raw['packages'][0])
    bonus.update(title='Optional extension using the required protocol',scope='optional')
    raw['packages'].append(bonus)
    plan=convert(raw,source)
    assert not resolve(plan,source,manual_revision(source))[1]
    assert all(plan.packages[-1].tasks[0].id not in c.task_ids for c in plan.classifications)


def test_genuinely_uncited_work_still_blocks(source):
    raw=response_for(source)
    raw['packages']=raw['packages'][:-1]
    plan=convert(raw,source)
    assert any('work classification has no accountable task' in e for e in resolve(plan,source,manual_revision(source))[1])
