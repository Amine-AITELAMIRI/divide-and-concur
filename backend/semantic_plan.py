"""The AI/code boundary for planning.

The model only ever describes work: titles, which source blocks it refers to,
how big it thinks each piece is, and what it thinks has to happen before what.
Everything with an identity in it -- package IDs, task IDs, dependency edges,
completion checks, accountability -- is built here from that description.

Two reasons I did it this way:

* A model that has to emit IDs will eventually emit an ID that does not exist,
  or silently drop one. Then you cannot tell a real omission from a typo.
* The model has to *name* a prerequisite work group, which forces it to look
  at the actual list it just produced. Counting array positions was, in my
  testing, the single most common way it got dependencies wrong.

Source references are integer selectors into a registry we send with the
request, so the model cannot invent a passage ID or an offset either.
"""
from collections import Counter
from typing import Literal, Annotated
from pydantic import Field, create_model

from .models import Record, Scores, Estimate, ComputeDemand
from .planning import (Plan, PlanPatch, Task, WorkPackage, Classification, Edge,
                       CompletionReview, Issue, VisualReview, expand_source_selectors)
from .drafts import DraftDeliverable
from .source_context import reading_units


class SemanticReferenceError(ValueError):
    """A parsed semantic response selected an invalid relationship."""


class BriefEstimate(Estimate):
    # The model has to say why a component is worth that many points, even
    # when it is zero. Zero-with-no-reason was a common way to hide work.
    rationale: str = Field(min_length=1, max_length=100)


class BriefScores(Scores):
    implementation: BriefEstimate
    experiment_preparation: BriefEstimate
    analysis_writing: BriefEstimate
    verification: BriefEstimate
    integration: BriefEstimate


INSTRUCTION = '''OUTPUT CONTRACT: return a COMPLETE semantic plan using this response schema, not patches or generated IDs. Source references are integer selectors from the supplied source registry. Never write quotations or offsets. packages and their tasks are arrays with distinct, meaningful group titles. Each prerequisite work_group names the exact title of another returned work group; do not count array positions or create reference IDs. Code resolves the names to its own IDs. Category decisions classify each source block exactly once through source_categories. Code generates IDs and derives accountability from task/criterion source selections. Required/optional source must be cited by matching required/optional work; shared constraints may be cited by either. Each package lists prerequisites needed to FINISH, with concrete handoff artifacts, plus an independence explanation when none are needed. Code builds both completion checks and dependency edges from that single declaration; do not emit duplicate graph representations. Optional reuse has blocking=false. Do not invent work for balance. Visual reviews are keyed by the attached page and its fixed finding fields; fill each assessment without adding IDs. Effort rationales must be short phrases (at most 100 characters each), including zero components. Preserve all actual assignment settings and criteria.'''

INSTRUCTION += ''' SOURCE CATEGORIES: required/optional means the block itself requests work or a deliverable, not merely that its subject is important. Headings, descriptive overviews, examples, supplied implementation, and descriptive table labels/values are supporting context, not extra tasks. Rubric, learning objectives, deadlines, software constraints and common experiment rules are shared. Context and shared sources may still be cited by tasks where needed. Do not hide an imperative obligation in context. Every required/optional block must be selected in at least one matching-scope task or acceptance criterion. Prefer the whole source-block selector for wrapped instructions, preserving all continuations. Classifications are decisions about the supplied wording, not new requirements.'''

CHOICE_INSTRUCTION = ''' MANDATORY CHOICES: When the assignment requires choosing one prompt, method or implementation, represent that as one required task/package, cite the choice instruction and all available option sources, and classify those operative option sources as required evidence of that choice. Preserve choose-one wording in criteria and count only one option in effort; never require every option. Optional means the entire extension may be skipped, not that a student may choose a different option within mandatory work. When consolidating optional option packages into a required choice, update their source categories in the same correction. Do not create extra tasks merely to match an outdated category.'''

INSTRUCTION += CHOICE_INSTRUCTION


def registry(source):
    """Every source thing the model may point at, in a stable order.

    Passages first (the fine-grained selectors), then whole blocks, which are
    the coarse ones. Returns the lookup list and the block records, because
    the category fields are built from the blocks.
    """
    units, _ = reading_units(source)
    blocks = []
    for unit in units:
        if unit['kind'] == 'source_block':
            blocks.append(unit)

    selectors = []
    for passage in source.passages:
        selectors.append(passage.id)
    for block in blocks:
        selectors.append(block['id'])

    return selectors, blocks


def _model(name, **fields):
    return create_model(name, __base__=Record, __module__='backend.planning', **fields)


def schema_for(source, visual_pages=()):
    """Build the response schema for this particular document.

    It has to be built per document because the source registry size and the
    list of layout findings both depend on the PDF.
    """
    selectors, blocks = registry(source)
    Ref = Annotated[int, Field(ge=0, lt=len(selectors), strict=True)]

    criterion = _model(
        'SemanticCriterion',
        text=(str, Field(min_length=1)),
        sources=(list[Ref], Field(min_length=1)),
    )

    task = _model(
        'SemanticTask',
        title=(str, ...),
        origin=(Literal['stated', 'inferred'], ...),
        necessity=(str, ...),
        sources=(list[Ref], Field(min_length=1)),
        criteria=(list[criterion], Field(min_length=1)),
        scores=(BriefScores, ...),
        compute=(ComputeDemand, ...),
    )

    prerequisite = _model(
        'SemanticPrerequisite',
        work_group=(str, Field(min_length=1)),
        blocking=(bool, ...),
        kind=(Literal['stated', 'inferred'], ...),
        explanation=(str, ...),
        artifact=(str, Field(min_length=1)),
        sources=(list[Ref], ...),
    )

    package = _model(
        'SemanticPackage',
        title=(str, ...),
        description=(str, ...),
        scope=(Literal['required', 'optional'], ...),
        alternative_group=(str | None, ...),
        inseparable=(bool, ...),
        tasks=(list[task], Field(min_length=1)),
        prerequisites=(list[prerequisite], ...),
        completion_explanation=(str, Field(min_length=1)),
    )

    # One field per source block, aliased to the block's selector index. That
    # way the model cannot skip a block: every block is a required field.
    category_fields = {}
    for i, block in enumerate(blocks):
        category_fields[f'b{i}'] = (
            Literal['required', 'optional', 'shared', 'context'],
            Field(alias=str(selectors.index(block['id']))),
        )
    categories = _model('SemanticCategories', **category_fields)

    issue = _model(
        'SemanticIssue',
        kind=(Literal['extraction', 'scope', 'coverage', 'estimate', 'dependency', 'assumption'], ...),
        severity=(Literal['info', 'review', 'blocking'], ...),
        allocation_impact=(Literal['advisory', 'blocking'], ...),
        impact_reason=(str, ...),
        message=(str, ...),
        sources=(list[Ref], ...),
    )

    # The document fixes both page membership and finding identity, so the
    # model fills in observations only. It never invents finding IDs and never
    # gets to decide which finding belongs to which page.
    from .layout import source_layout
    findings = source_layout(source)['findings']
    assessment = _model(
        'SemanticAssessment',
        outcome=(Literal['clear', 'advisory', 'blocking'], ...),
        observation=(str, Field(min_length=1, max_length=2000)),
    )

    page_fields = {}
    for page in sorted(set(visual_pages)):
        if page not in [p.number for p in source.pages]:
            raise ValueError('Unknown visual review page.')
        fields = {}
        for i, finding in enumerate(findings):
            if finding['page'] == page:
                fields[f'f{i}'] = (assessment, Field(alias=finding['id']))
        assessments = _model(f'SemanticFindingsPage{page}', **fields)
        review = _model(
            f'SemanticVisualPage{page}',
            observation=(str, Field(min_length=1, max_length=2000)),
            needs_review=(bool, ...),
            finding_assessments=(assessments, ...),
        )
        page_fields[f'p{page}'] = (review, Field(alias=str(page)))
    visual = _model('SemanticVisualReviews', **page_fields)

    return _model(
        'SemanticPlan',
        packages=(list[package], Field(min_length=1)),
        source_categories=(categories, ...),
        issues=(list[issue], ...),
        assumptions=(list[str], ...),
        visual_reviews=(visual, ...),
        summary=(str, ...),
    )


def request_data(data, source):
    """Turn stored passage/block IDs back into the integer selectors."""
    selectors, _ = registry(source)
    lookup = {}
    for index, value in enumerate(selectors):
        lookup[value] = index

    def walk(value, field=None):
        if isinstance(value, str):
            if field in ('id', 'unit_id', 'passage_ids'):
                return lookup.get(value, value)
            return value
        if isinstance(value, list):
            return [walk(item, field) for item in value]
        if isinstance(value, dict):
            return {key: walk(item, key) for key, item in value.items()}
        return value

    # Page images are passed through untouched. They are not text and must not
    # be shortened or copied around.
    result = {}
    for key, value in data.items():
        if key == '_page_images':
            continue
        result[key] = walk(value)
    if '_page_images' in data:
        result['_page_images'] = data['_page_images']
    return result


def compact_request(data, source):
    """Lossless column encoding: one record per source passage.

    Columns are declared once; page, block and section membership are inherited.
    Common metadata is declared once with explicit per-line exceptions, including
    OCR/visual anchors and unreliable extraction. Text and geometry never change.
    """
    result = dict(data)
    if 'passages' not in result:
        return result

    passages = {}
    for passage in result.pop('passages'):
        passages[passage['id']] = passage

    result['source_order'] = list(passages)
    units = result.pop('reading_units')

    columns = ['id', 'text', 'bbox']
    defaults = {key: Counter(p[key] for p in passages.values()).most_common(1)[0][0]
                for key in ('source_kind', 'unreliable')}
    result['source_defaults'] = defaults
    selectors, _ = registry(source)

    result['source_columns'] = columns
    result['source_blocks'] = []
    for unit in units:
        if unit['kind'] != 'source_block':
            continue
        rows = []
        for passage_id in unit['passage_ids']:
            row = []
            for key in columns:
                row.append(passages[passage_id][key])
            rows.append(row)
        overrides = {}
        for passage_id in unit['passage_ids']:
            passage = passages[passage_id]
            inherited = {**defaults, 'section_role': unit['role']}
            changed = {key: passage[key] for key, value in inherited.items()
                       if passage[key] != value}
            if changed:
                overrides[str(passage_id)] = changed
        block = {
            'source': unit['id'],
            'label': selectors[unit['id']],
            'page': unit['page'],
            'role': unit['role'],
            'lines': rows,
        }
        if overrides:
            block['line_overrides'] = overrides
        result['source_blocks'].append(block)

    result['source_encoding'] = (
        'Each line follows source_columns. Its page and unit_id come from the containing block; '
        'section_role inherits block.role. source_defaults apply to every line unless replaced '
        'by block.line_overrides keyed by the line selector. '
        'Block source selects ALL its lines. Its label matches ledger-* validation diagnostics; '
        'select the numeric source, never the label. Text and coordinates are unchanged; '
        'geometric_rows retain cross-block cell relationships.')
    return result


def convert(response, source, previous=None, identities=None):
    """Turn a semantic response into real Plan records with real IDs."""
    import copy

    if isinstance(response, dict):
        raw = copy.deepcopy(response)
    else:
        raw = response.model_dump(by_alias=True)

    selectors, blocks = registry(source)

    def refs(indices):
        # Selectors must be plain ints. bool is an int in Python and the
        # schema has bitten me on that before, so check the type explicitly.
        for index in indices:
            if type(index) is not int or not 0 <= index < len(selectors):
                raise SemanticReferenceError('Unknown source selector.')
        resolved = []
        for index in indices:
            resolved.append(selectors[index])
        return list(dict.fromkeys(resolved))

    # Titles carry the meaning; the model must not count array positions to
    # wire dependencies. Only an exact, unambiguous normalized title resolves.
    titles = {}
    for i, package in enumerate(raw['packages']):
        key = ' '.join(package['title'].split()).casefold()
        if not key or key in titles:
            raise SemanticReferenceError(
                'Work groups must have distinct, nonempty titles to resolve prerequisites unambiguously.')
        titles[key] = i

    if identities is None:
        identities = []
        for i, package in enumerate(raw['packages']):
            task_ids = []
            for j in range(len(package['tasks'])):
                task_ids.append(f'task-{i + 1:03d}-{j + 1:03d}')
            identities.append({'id': f'pkg-{i + 1:03d}', 'tasks': task_ids})

    packages = []
    edges = []
    reviews = []

    for i, raw_package in enumerate(raw['packages']):
        package_id = identities[i]['id']
        tasks = []
        for j, raw_task in enumerate(raw_package['tasks']):
            criteria = []
            for raw_criterion in raw_task['criteria']:
                criteria.append(DraftDeliverable(
                    text=raw_criterion['text'],
                    passage_ids=refs(raw_criterion['sources']),
                ))
            tasks.append(Task(
                id=identities[i]['tasks'][j],
                title=raw_task['title'],
                origin=raw_task['origin'],
                necessity=raw_task['necessity'],
                passage_ids=refs(raw_task['sources']),
                criteria=criteria,
                scores=raw_task['scores'],
                compute=raw_task['compute'],
            ))

        packages.append(WorkPackage(
            id=package_id,
            tasks=tasks,
            title=raw_package['title'],
            description=raw_package['description'],
            scope=raw_package['scope'],
            alternative_group=raw_package['alternative_group'],
            inseparable=raw_package['inseparable'],
        ))

        needed = []
        for prerequisite in raw_package['prerequisites']:
            index = titles.get(' '.join(prerequisite['work_group'].split()).casefold())
            if index is None or index == i:
                raise SemanticReferenceError(
                    f'Work group {raw_package["title"]!r} selects invalid prerequisite '
                    f'{prerequisite["work_group"]!r}. Name a different existing work group by '
                    f'its exact title. Preserve the full catalog and select the actual upstream '
                    f'work; do not guess or silently discard a required handoff.')
            upstream = identities[index]['id']
            edges.append(Edge(
                source=upstream,
                target=package_id,
                passage_ids=refs(prerequisite['sources']),
                blocking=prerequisite['blocking'],
                kind=prerequisite['kind'],
                explanation=prerequisite['explanation'],
                artifact=prerequisite['artifact'],
            ))
            if prerequisite['blocking']:
                needed.append(upstream)

        reviews.append(CompletionReview(
            package_id=package_id,
            prerequisite_package_ids=list(dict.fromkeys(needed)),
            explanation=raw_package['completion_explanation'],
        ))

    visual_reviews = []
    for page, review in raw['visual_reviews'].items():
        assessments = []
        for finding_id, assessment in review['finding_assessments'].items():
            assessments.append(dict(finding_id=finding_id, **assessment))
        visual_reviews.append(VisualReview(
            page=int(page),
            observation=review['observation'],
            needs_review=review['needs_review'],
            finding_assessments=assessments,
        ))

    # Build a temporary plan and expand it first, so that a block selection
    # and the passage selections inside that block mean exactly the same thing
    # for accountability and for the downstream highlights.
    interim = Plan(
        packages=packages,
        classifications=[Classification(
            id='temporary', category='context', passage_ids=[selectors[0]],
            task_ids=[], summary='')],
        dependencies=edges,
        completion_reviews=reviews,
        issues=[],
        assumptions=raw['assumptions'],
        visual_reviews=visual_reviews,
    )
    result = expand_source_selectors(interim, source)

    evidence = {}
    for package in result.packages:
        for task in package.tasks:
            cited = set(task.passage_ids)
            for criterion in task.criteria:
                cited |= set(criterion.passage_ids)
            evidence[task.id] = cited

    expected = set()
    for block in blocks:
        expected.add(str(selectors.index(block['id'])))
    if set(raw['source_categories']) != expected:
        raise SemanticReferenceError('Every source block must have exactly one category.')

    result.classifications = []
    for block in blocks:
        selector = selectors.index(block['id'])
        category = raw['source_categories'][str(selector)]

        citing = []
        for package in result.packages:
            for task in package.tasks:
                if evidence[task.id].intersection(block['passage_ids']):
                    citing.append((package.scope, task.id))

        accountable = []
        for scope, task_id in citing:
            if scope == category:
                accountable.append(task_id)

        # If nothing matches, keep the existing evidence anyway. Filtering it
        # out would report a scope mismatch as "missing work", and then review
        # could not see which existing task needs its scope corrected.
        # Validation still blocks the mismatch; compilation changes no scope.
        if not accountable and category in ('required', 'optional'):
            for _, task_id in citing:
                accountable.append(task_id)

        result.classifications.append(Classification(
            id='ledger-' + block['id'].removeprefix('unit:'),
            category=category,
            task_ids=accountable,
            passage_ids=block['passage_ids'],
            summary=f"Source page {block['page']}",
        ))

    for i, issue in enumerate(raw['issues']):
        selected = refs(issue.pop('sources'))
        result.issues.append(Issue(
            id=f'issue-{i + 1:03d}',
            passage_ids=selected,
            task_ids=[],
            **issue,
        ))

    result = expand_source_selectors(result, source)
    for issue in result.issues:
        affected = []
        for task_id, owned in evidence.items():
            if owned.intersection(issue.passage_ids):
                affected.append(task_id)
        issue.task_ids = affected

    if previous is None:
        return result

    kept_package_ids = set()
    for package in result.packages:
        kept_package_ids.add(package.id)
    removed_packages = []
    for package in previous.packages:
        if package.id not in kept_package_ids:
            removed_packages.append(package.id)

    kept_classification_ids = set()
    for classification in result.classifications:
        kept_classification_ids.add(classification.id)
    removed_classifications = []
    for classification in previous.classifications:
        if classification.id not in kept_classification_ids:
            removed_classifications.append(classification.id)

    return PlanPatch(
        upsert_packages=result.packages,
        remove_package_ids=removed_packages,
        upsert_classifications=result.classifications,
        remove_classification_ids=removed_classifications,
        dependencies=result.dependencies,
        completion_reviews=result.completion_reviews,
        issues=result.issues,
        assumptions=result.assumptions,
        visual_reviews=result.visual_reviews,
        summary=raw['summary'],
    )
