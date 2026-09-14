from .models import Revision, Source
from collections import defaultdict
from .pdf import range_chars


def validate(rev: Revision, source: Source, final=False):
    errors = []
    mids = {m.id for m in rev.members}
    ids = [r.id for r in rev.requirements]
    if len(ids) != len(set(ids)):
        errors.append("Requirement IDs must be unique.")
    coverage = defaultdict(set)
    for r in rev.requirements:
        if r.category == "assignable" and r.effort <= 0:
            errors.append(f"{r.id}: assignable work needs positive relative effort.")
        if r.category != "assignable" and r.owner is not None:
            errors.append(f"{r.id}: only assignable requirements can have an owner.")
        if r.owner is not None and r.owner not in mids:
            errors.append(f"{r.id}: unknown member.")
        if final and r.category == "assignable" and r.owner is None:
            errors.append(f"{r.id}: unassigned requirement.")
        for ref in r.refs:
            try:
                p, _ = range_chars(source, ref)
                indices = set(range(ref.start, ref.end))
                if any(i in coverage[p.id] and not p.text[i].isspace() for i in indices):
                    errors.append(f"{r.id}: source passage overlaps another requirement.")
                coverage[p.id].update(indices)
            except ValueError as exc:
                errors.append(str(exc))
        for deliverable in r.deliverables:
            if not deliverable.refs:
                errors.append(f"{r.id}: deliverable needs source evidence.")
            for ref in deliverable.refs:
                try:
                    range_chars(source, ref)
                except ValueError as exc:
                    errors.append(str(exc))
        for ref in r.context_refs:
            try:
                range_chars(source, ref)
            except ValueError as exc:
                errors.append(str(exc))
    for p in source.passages:
        if any(not ch.isspace() and i not in coverage[p.id] for i, ch in enumerate(p.text)):
            errors.append(f"Unclassified source text in {p.id}.")
    for d in rev.dependencies:
        if d.source not in ids or d.target not in ids or d.source == d.target:
            errors.append("Dependency must reference two different known requirement IDs.")
        if d.kind == "stated" and not d.refs:
            errors.append("Stated dependencies require source evidence.")
        for ref in d.refs:
            try:
                range_chars(source, ref)
            except ValueError as exc:
                errors.append(str(exc))
    return list(dict.fromkeys(errors))


def metrics(rev: Revision):
    assigned = [r for r in rev.requirements if r.category == "assignable"]
    total = sum(r.effort for r in assigned)
    loads = []
    for m in rev.members:
        own = 0
        for r in assigned:
            if r.owner == m.id:
                own += r.effort
        count = 0
        for r in assigned:
            if r.owner == m.id:
                count += 1
        share = round(100 * own / total, 1) if total else 0
        loads.append({"member_id": m.id, "target": m.target, "estimated": share, "count": count})

    owners = {r.id: r.owner for r in assigned}
    handoffs = [d.model_dump() for d in rev.dependencies
                if owners.get(d.source) and owners.get(d.target)
                and owners[d.source] != owners[d.target]]

    positive = [m for m in rev.members if m.target > 0]
    empty = []
    for m in positive:
        if not any(r.owner == m.id for r in assigned):
            empty.append(m.name)

    issues = []
    if not assigned:
        issues.append("No assignable requirements identified. Review source categories before approving.")
    if len(assigned) < len(positive):
        issues.append("Fewer source requirements than positive-share members. An independent distribution may be impossible; do not invent subrequirements.")
    elif empty:
        issues.append("Positive-share members without work: " + ", ".join(empty))

    return {
        "workloads": loads,
        "handoffs": handoffs,
        "unassigned": [r.id for r in assigned if not r.owner],
        "unresolved": [r.id for r in rev.requirements if r.needs_review],
        "compromises": issues,
    }


def distribution_errors(rev):
    assigned = [r for r in rev.requirements if r.category == "assignable"]
    positive = [m for m in rev.members if m.target > 0]
    if len(assigned) >= len(positive):
        errors = []
        for m in positive:
            if not any(r.owner == m.id for r in assigned):
                errors.append(f"{m.name} has a positive target but no work.")
        return errors
    return []
