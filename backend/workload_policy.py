"""Source classifications, not task titles, determine whether rules are work."""


def shared_only_task_errors(revision):
    """Reject scored tasks whose entire evidence is shared rules/supporting text.

    Unknown or incomplete evidence is left to source validation. Necessary work
    citing an operative requirement remains eligible, including inferred support.
    This never mutates a saved plan or silently removes an actual deliverable.
    """
    if revision.format_version != 3:
        return []
    by_passage = {}
    for classification in revision.classifications:
        for ref in classification.refs:
            by_passage.setdefault(ref.passage_id, []).append(
                (ref.start, ref.end, classification.category))
    errors = []
    for package in revision.requirements:
        if package.category != 'assignable':
            continue
        for task in package.tasks:
            refs = task.refs + [ref for criterion in task.criteria for ref in criterion.refs]
            fully_supporting = bool(refs)
            has_shared = False
            for ref in refs:
                intervals = sorted((max(start, ref.start), min(end, ref.end), category)
                    for start, end, category in by_passage.get(ref.passage_id, [])
                    if start < ref.end and ref.start < end)
                cursor = ref.start
                for start, end, category in intervals:
                    has_shared |= category == 'shared'
                    if category not in ('shared', 'context') or start > cursor:
                        fully_supporting = False
                    cursor = max(cursor, end)
                if cursor < ref.end or ref.start >= ref.end:
                    fully_supporting = False
            if fully_supporting and has_shared:
                errors.append(
                    f'{task.id}: shared instructions cannot be a separately scored task. '
                    'All task and criterion evidence is shared rules or supporting context. '
                    'Remove this duplicate task (and an empty package and its dependencies); '
                    'keep the rules in Shared instructions with zero workload. If the source '
                    'requests a distinct integration deliverable, classify and cite that '
                    'operative requirement instead. Do not reclassify common rules merely '
                    'to retain a task.')
    return errors
