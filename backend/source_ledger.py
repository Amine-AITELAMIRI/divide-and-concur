"""Document-specific structured outputs: one mandatory classification per source block.

The schema owns source bookkeeping. AI still owns scope, task grouping and estimates.
No assignment-specific text, task IDs, owners or corrections live in this adapter.
"""
from functools import lru_cache
from typing import Literal
from pydantic import Field, create_model
from .models import Record
from .planning import WorkPackage, Edge, Issue, VisualReview, CompletionReview, Plan, PlanPatch, Classification
from .source_context import reading_units


class UnitDecision(Record):
    category: Literal['required','optional','shared','context']
    task_ids: list[str]


@lru_cache(maxsize=16)
def schemas(unit_ids):
    ledger=create_model('CompleteSourceLedger',__base__=Record,__module__='backend.planning',
        **{f'unit_{i}':(UnitDecision,Field(alias=unit)) for i,unit in enumerate(unit_ids)})
    common={'source_ledger':(ledger,...),'dependencies':(list[Edge],...),
            'completion_reviews':(list[CompletionReview],...),
            'issues':(list[Issue],...),'assumptions':(list[str],...),
            'visual_reviews':(list[VisualReview],...)}
    catalog=create_model('SourceLedgerCatalog',__base__=Record,__module__='backend.planning',
        packages=(list[WorkPackage],Field(min_length=1)),**common)
    review=create_model('SourceLedgerReview',__base__=Record,__module__='backend.planning',
        upsert_packages=(list[WorkPackage],...),remove_package_ids=(list[str],...),summary=(str,...),**common)
    return catalog,review


def schema_for(source, patch=False):
    units,_=reading_units(source)
    return schemas(tuple(u['id'] for u in units if u['kind']=='source_block'))[int(patch)]


def convert(response, source, previous=None):
    units,_=reading_units(source)
    units=[u for u in units if u['kind']=='source_block']
    lookup={p.id:p for p in source.passages}
    raw=response.model_dump(by_alias=True)
    ledger=raw.pop('source_ledger')
    # Also validate conversions made outside the provider's strict schema path.
    if set(ledger)!={u['id'] for u in units}:
        raise ValueError('The response must classify every source block exactly once.')
    classifications=[Classification(id='ledger-'+u['id'].removeprefix('unit:'),
        category=ledger[u['id']]['category'],task_ids=ledger[u['id']]['task_ids'],
        passage_ids=u['passage_ids'],summary=f"Page {u['page']}: "+lookup[u['passage_ids'][0]].text.strip()[:140])
        for u in units]
    if previous is None:
        return Plan(**raw,classifications=classifications)
    current={c.id for c in classifications}
    return PlanPatch(**raw,upsert_classifications=classifications,
        remove_classification_ids=[c.id for c in previous.classifications if c.id not in current])


INSTRUCTION='''Use source_ledger to classify EVERY listed block exactly once. The ledger is a complete replacement, never a sparse patch. Do not put classification objects elsewhere. A block may support several tasks; list only existing accountable task IDs with matching evidence. Required/optional blocks need at least one accountable task. Shared rules and background have empty task_ids. Keep all referenced task IDs in the returned catalog or retained packages. Do not omit tasks to shorten the answer. Treat headings as context, rubric/learning goals/deadlines/common submission formats and reproducibility rules as shared, and supplied code as context unless the block itself instructs implementation. Criteria must cite actual instructional paragraphs as well as supplied code. This structure replaces the earlier free-form classifications list.'''

INSTRUCTION+=''' For EVERY resulting package return one completion_review, including optional packages conditionally. Independently inspect its acceptance criteria and ask what outputs from other packages are needed to FINISH it. List those prerequisite_package_ids and explain the actual input artifacts; for independent packages explain why no other package's result is needed. Required test execution needs the implementations being tested; comparisons need both implementations; final reports need actual test results and final illustrations. Preparing fixtures, scaffolds or report outlines early does NOT remove a completion prerequisite. Add a blocking=true dependency for each listed direct prerequisite with source evidence and an artifact. Use blocking=false only for truly optional reuse. The review and graph must agree. Do not infer that a graph is complete just because it has no cycles. Return the full review list after every patch, including retained packages.'''


def completion_errors(plan):
    """Check an explicit per-package completion audit against the handoff graph."""
    ids={p.id for p in plan.packages}
    seen=set()
    errors=[]
    task_owners={}
    for p in plan.packages:
        for t in p.tasks:task_owners.setdefault(t.id,set()).add(p.id)
    ambiguous={t for t,owners in task_owners.items() if len(owners)>1 or t in ids}
    def endpoint(value):
        if value in ambiguous:return None
        return next(iter(task_owners[value])) if value in task_owners else value
    edges={(endpoint(e.source),endpoint(e.target)) for e in plan.dependencies if e.blocking}
    for review in plan.completion_reviews:
        pid=review.package_id
        if pid not in ids or pid in seen:errors.append(f'Completion review must name each known package once: {pid}.')
        seen.add(pid)
        for needed in review.prerequisite_package_ids:
            if needed not in ids or needed==pid:errors.append(f'{pid}: completion prerequisite must be a different known package: {needed}.')
            elif needed in ambiguous or pid in ambiguous:
                error='Completion dependencies cannot be checked until ambiguous task/package IDs are corrected.'
                if error not in errors:errors.append(error)
            elif (needed,pid) not in edges:errors.append(f'{pid}: completion needs {needed}, but its blocking artifact dependency is missing. Early preparation does not remove the final handoff.')
    for pid in sorted(ids-seen):errors.append(f'{pid}: missing independent completion-input review.')
    return errors
