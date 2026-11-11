"""Everything the app checks itself before it trusts a generated plan.

The AI proposes
this module decides whether the proposal is internally
consistent and actually anchored in the source. Nothing here asks a model
anything -- if a plan fails here, the failure is reproducible.

The checks fall into a few groups:
  * identity: no duplicate IDs, no task ID reused as a package ID
  * coverage: every non-space character of the source is classified once
  * scope: required source is answered by required work, and vice versa
  * evidence: every reference actually resolves to real characters
  * graph: dependencies point at real packages and contain no cycle
  * effort: package effort is exactly the sum of its task scores
  * approval: on the final pass, nothing is left unreviewed or unassigned
"""
from collections import Counter, defaultdict

from .models import issue_blocks
from .pdf import range_chars
from .allocation import active, totals


def validate_plan(rev, source, final=False, require_review=True):
    errors = []
    coverage = defaultdict(set)

    member_ids = set()
    for member in rev.members:
        member_ids.add(member.id)
    positive_ids = set()
    for member in rev.members:
        if member.target > 0:
            positive_ids.add(member.id)

    from .workload_policy import shared_only_task_errors
    errors.extend(shared_only_task_errors(rev))

    packages = []
    for requirement in rev.requirements:
        if requirement.category == 'assignable':
            packages.append(requirement)
    package_ids = set()
    for package in packages:
        package_ids.add(package.id)

    tasks = []
    for package in packages:
        for task in package.tasks:
            tasks.append(task)
    task_ids = set()
    for task in tasks:
        task_ids.add(task.id)
    task_map = {}
    for task in tasks:
        task_map[task.id] = task

    # ---- identity -------------------------------------------------------
    id_groups = [
        ('Package', [r.id for r in rev.requirements]),
        ('Task', [t.id for t in tasks]),
        ('Classification', [c.id for c in rev.classifications]),
        ('Issue', [i.id for i in rev.planning_issues]),
    ]
    for label, ids in id_groups:
        counts = Counter(ids)
        duplicates = []
        for key, count in counts.items():
            if count > 1:
                duplicates.append(key)
        if duplicates:
            errors.append(f'{label} IDs must be unique. Duplicated: ' + ', '.join(duplicates) + '.')

    for task_id in sorted(task_ids & package_ids):
        errors.append(
            f'Task ID {task_id!r} collides with a package ID; keep task and package IDs distinct.')

    # A required choice ("use Python or R") is one package, not one per option.
    required_choices = defaultdict(list)
    for package in packages:
        if package.scope == 'required' and package.alternative_group:
            required_choices[package.alternative_group].append(package.id)
    for group, ids in required_choices.items():
        if len(ids) > 1:
            errors.append(
                f'Required alternative group {group!r} counts multiple implementations as '
                'mandatory: ' + ', '.join(ids) + '. Represent the required choice as one '
                'package covering the permitted options, without requiring all of them.')

    def evidence(refs, label):
        for ref in refs:
            try:
                range_chars(source, ref)
            except ValueError as exc:
                errors.append(f'{label}: {exc}')

    # ---- classifications and coverage -----------------------------------
    for classification in rev.classifications:
        evidence(classification.refs, classification.id)

        for ref in classification.refs:
            passage = None
            for candidate in source.passages:
                if candidate.id == ref.passage_id:
                    passage = candidate
                    break
            if passage is None:
                continue

            indices = set()
            for i in range(ref.start, min(ref.end, len(passage.text))):
                if not passage.text[i].isspace():
                    indices.add(i)

            if coverage[passage.id] & indices:
                errors.append(f'{classification.id}: source classification overlaps at {passage.id}.')
            coverage[passage.id] |= indices

        unknown = set(classification.task_ids) - task_ids
        if unknown:
            errors.append(f'{classification.id}: unknown task reference.')
        if classification.category in ('required', 'optional') and not classification.task_ids:
            errors.append(f'{classification.id}: work classification has no accountable task.')

        if classification.category not in ('required', 'optional'):
            continue

        for task_id in classification.task_ids:
            package = None
            for candidate in packages:
                for task in candidate.tasks:
                    if task.id == task_id:
                        package = candidate
                        break
                if package is not None:
                    break

            if package is not None and package.scope != classification.category:
                errors.append(
                    f'{classification.id}: source is classified {classification.category}, but '
                    f'its existing evidence is cited by {task_id} in {package.scope} group '
                    f'{package.id} ({package.title}). Correct the source category or group scope '
                    'against the assignment; do not add duplicate work. A mandatory choose-one '
                    'task is required, including its alternative prompt sources; its criteria '
                    'must preserve the choice and its effort must count only one option. Genuine '
                    'optional extensions remain optional.')

            if task_id not in task_map:
                continue

            # The task has to actually cite the text it is being held
            # accountable for, otherwise the classification is decorative.
            task_evidence = list(task_map[task_id].refs)
            for criterion in task_map[task_id].criteria:
                task_evidence.extend(criterion.refs)

            overlaps = False
            for a in classification.refs:
                for b in task_evidence:
                    if a.passage_id == b.passage_id and a.start < b.end and b.start < a.end:
                        overlaps = True
                        break
                if overlaps:
                    break
            if not overlaps:
                errors.append(
                    f'{classification.id}: accountable task {task_id} must cite its classified source.')

    # Nothing may fall through the cracks: every visible character has to be
    # classified somewhere, even if only as shared context.
    for passage in source.passages:
        for i, char in enumerate(passage.text):
            if char.isspace():
                continue
            if i not in coverage[passage.id]:
                errors.append(f'Unclassified source text in {passage.id}.')
                break

    # ---- packages, tasks and effort -------------------------------------
    for requirement in rev.requirements:
        evidence(requirement.refs + requirement.context_refs, requirement.id)

        if requirement.category != 'assignable':
            if requirement.tasks:
                errors.append(f'{requirement.id}: supporting source records cannot contain scored tasks.')
            if requirement.owner is not None or requirement.effort != 0:
                errors.append(f'{requirement.id}: source rules/context cannot carry workload.')
            continue

        if not requirement.tasks or not requirement.title.strip() or not requirement.description.strip():
            errors.append(f'{requirement.id}: package needs tasks, title and description.')
        if requirement.owner is not None and requirement.owner not in member_ids:
            errors.append(f'{requirement.id}: unknown member.')
        if requirement.owner is not None and requirement.owner not in positive_ids:
            errors.append(f'{requirement.id}: owner must have a positive target share.')
        if requirement.owner_locked and (not requirement.owner or not active(requirement)):
            errors.append(f'{requirement.id}: lock requires an active package and owner.')
        if requirement.scope == 'required' and not requirement.selected:
            errors.append(f'{requirement.id}: required work cannot be deselected.')
        if not active(requirement) and requirement.owner is not None:
            errors.append(f'{requirement.id}: inactive optional work must be unassigned.')
        if abs(requirement.effort - totals(requirement)) > 0.0001:
            errors.append(f'{requirement.id}: effort must equal task score totals.')

        for task in requirement.tasks:
            evidence(task.refs, task.id)

            if task.compute_count_confirmed:
                if task.compute.count() is None or not task.compute.unit.strip():
                    errors.append(f'{task.id}: a confirmed compute product needs known factors and a unit.')
            if task.origin == 'inferred' and not task.necessity.strip():
                errors.append(f'{task.id}: inferred work needs a necessity explanation.')
            if task.scores.total() <= 0:
                errors.append(f'{task.id}: task effort must be positive.')

            for criterion in task.criteria:
                if not criterion.refs:
                    errors.append(f'{task.id}: acceptance criterion needs evidence.')
                evidence(criterion.refs, task.id)

                # Criterion evidence has to live inside the package it
                # belongs to, otherwise the highlight points somewhere the
                # task does not own.
                for ref in criterion.refs:
                    inside = False
                    for own in requirement.refs + requirement.context_refs:
                        if own.passage_id == ref.passage_id and own.start <= ref.start and own.end >= ref.end:
                            inside = True
                            break
                    if not inside:
                        errors.append(f'{task.id}: criterion evidence must be linked to the package.')

        if final and active(requirement) and not requirement.owner:
            errors.append(f'{requirement.id}: unassigned work.')
        if final and require_review and (requirement.estimate_stale or requirement.needs_review):
            errors.append(f'{requirement.id}: review source and stale estimate before approval.')

    optional_groups = Counter()
    for package in packages:
        if package.scope == 'optional' and package.selected and package.alternative_group:
            optional_groups[package.alternative_group] += 1
    for count in optional_groups.values():
        if count > 1:
            errors.append('Select only one optional alternative per group.')
            break

    # ---- dependency graph -----------------------------------------------
    adjacency = defaultdict(list)
    for dependency in rev.dependencies:
        if (dependency.source not in package_ids or dependency.target not in package_ids
                or dependency.source == dependency.target):
            errors.append('Dependency must connect different known work packages.')
        if dependency.kind == 'stated' and not dependency.refs:
            errors.append('Stated dependency needs evidence.')
        if not dependency.artifact.strip():
            errors.append('Dependency needs a handoff artifact.')
        evidence(dependency.refs, 'Dependency')

        if dependency.blocking:
            adjacency[dependency.source].append(dependency.target)

        source_package = None
        target_package = None
        for package in packages:
            if package.id == dependency.source:
                source_package = package
            if package.id == dependency.target:
                target_package = package

        if dependency.blocking and source_package and target_package:
            if active(target_package) and not active(source_package):
                errors.append(
                    f'{target_package.id}: depends on inactive optional work {source_package.id}.')

    visiting = set()
    visited = set()

    def has_cycle(node):
        if node in visiting:
            return True
        if node in visited:
            return False
        visiting.add(node)
        for neighbour in adjacency[node]:
            if has_cycle(neighbour):
                return True
        visiting.remove(node)
        visited.add(node)
        return False

    for package_id in package_ids:
        if has_cycle(package_id):
            errors.append('Dependencies contain a cycle.')
            break

    # ---- issues ---------------------------------------------------------
    for issue in rev.planning_issues:
        evidence(issue.refs, issue.id)
        unknown = set(issue.task_ids) - task_ids
        if unknown:
            errors.append(f'{issue.id}: unknown affected task.')
        if final and require_review and issue_blocks(issue):
            errors.append(f'{issue.id}: {issue.message}')

    if final and require_review:
        from .source_review import source_checks
        for issue in source_checks(rev, source):
            if issue_blocks(issue):
                errors.append(issue.message)

        if rev.planning_check_stale:
            errors.append('Review the changed plan before approval.')

        from .layout import source_layout, visual_assessment, layout_review_errors
        errors.extend(layout_review_errors(rev, source))

        uninspected = []
        for finding in source_layout(source)['findings']:
            if not finding['id'].startswith('extraction-'):
                continue
            if not visual_assessment(rev, source, finding):
                uninspected.append(finding)
        if uninspected and not rev.extraction_acknowledged:
            errors.append('Review and acknowledge extraction warnings before approval.')

    # dict.fromkeys keeps order and drops repeats: the same missing field
    # often shows up several times and once is enough.
    return list(dict.fromkeys(errors))


def sync_source_records(rev):
    """Rebuild the read-only shared/context records from classifications.

    These records exist so the UI can show "shared instructions" as a block
    without giving them an owner or an effort. They are derived, never edited.
    """
    from .models import Requirement

    kept = []
    for requirement in rev.requirements:
        if requirement.category == 'assignable':
            kept.append(requirement)

    derived = []
    for classification in rev.classifications:
        if classification.category not in ('shared', 'context'):
            continue
        derived.append(Requirement(
            id='source-' + classification.id,
            title=classification.summary[:160],
            description=classification.summary,
            category=classification.category,
            refs=classification.refs,
            effort=0,
        ))

    rev.requirements = kept + derived
    return rev


def normalize_edit(old, new):
    """Recompute everything the server owns before a client edit is saved.

    A client can send any revision it likes. This is where derived values
    (effort, deliverables) get recomputed, and where editing something real
    invalidates the review and allocation the organizer already did.
    """
    if (old.project_type != new.project_type or old.project_description != new.project_description) and old.format_version in (2, 3):
        raise ValueError("The project type and description are fixed for this generated split. Upload a new project to change it.")
    if new.format_version != 3:
        return new
    if old.format_version != 3:
        raise ValueError('Generate a scored proposal to upgrade a legacy revision.')

    # Source interpretation is server-owned; the client cannot rewrite it.
    new.source_interpretations = old.source_interpretations

    prior = {}
    for requirement in old.requirements:
        prior[requirement.id] = requirement

    changed = False
    allocation_changed = old.members != new.members or old.dependencies != new.dependencies

    for requirement in new.requirements:
        before = prior.get(requirement.id)

        if requirement.category == 'assignable':
            requirement.effort = totals(requirement)
            deliverables = []
            for task in requirement.tasks:
                for criterion in task.criteria:
                    deliverables.append(criterion)
            requirement.deliverables = deliverables
            if not active(requirement):
                requirement.owner = None
                requirement.owner_locked = False

        if before is None:
            requirement.estimate_stale = True
            changed = True
            allocation_changed = True
            continue

        # If the compute factors changed, the old confirmation no longer
        # applies to them.
        old_tasks = {}
        for task in before.tasks:
            old_tasks[task.id] = task
        for task in requirement.tasks:
            if task.id in old_tasks and task.compute != old_tasks[task.id].compute:
                task.compute_count_confirmed = False

        meaning = _meaning(requirement) != _meaning(before)

        old_scores = []
        for task in before.tasks:
            old_scores.append(task.scores)
        new_scores = []
        for task in requirement.tasks:
            new_scores.append(task.scores)
        scores_changed = new_scores != old_scores

        if meaning and requirement.category == 'assignable':
            requirement.estimate_stale = True

        if meaning or scores_changed:
            changed = True
        if (meaning or scores_changed or requirement.owner != before.owner
                or requirement.owner_locked != before.owner_locked):
            allocation_changed = True

    prior_ids = set(prior)
    new_ids = set()
    for requirement in new.requirements:
        new_ids.add(requirement.id)
    if prior_ids != new_ids:
        changed = True
        allocation_changed = True

    if old.classifications != new.classifications or old.dependencies != new.dependencies:
        changed = True

    if changed:
        new.planning_check_stale = True
        new.review_decisions = {}

    if allocation_changed:
        new.allocation = {**old.allocation, 'stale': True}

    return sync_source_records(new)


def _meaning(requirement):
    """The parts of a package that actually change what the work is."""
    tasks = []
    for task in requirement.tasks:
        tasks.append((task.id, task.title, task.origin, task.necessity,
                      task.refs, task.criteria, task.compute))
    return (requirement.title, requirement.description, requirement.deliverables,
            requirement.refs, requirement.context_refs, requirement.scope,
            requirement.selected, tasks)
