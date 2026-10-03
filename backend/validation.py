from .models import issue_blocks
from collections import defaultdict
from .models import Revision, Source
from .pdf import range_chars


def is_unclassified(rev: Revision):
    """Upload placeholders are source fragments, not a proposed allocation."""
    return rev.format_version == 1 and all(
        r.category == "assignable" and r.owner is None and r.needs_review
        for r in rev.requirements
    )


def validate(rev: Revision, source: Source, final=False, require_review=True):
    if rev.format_version == 3:
        from .planning_validation import validate_plan
        return validate_plan(rev, source, final, require_review)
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
        if final and rev.format_version == 2 and r.category == "assignable":
            if not r.title.strip() or not r.description.strip() or not r.deliverables:
                errors.append(f"{r.id}: work package needs a title, description and source-linked deliverables.")
        if final and r.category == "assignable" and r.owner is None:
            errors.append(f"{r.id}: unassigned requirement.")
        if final and require_review and r.needs_review:
            errors.append(f"{r.id}: source classification needs review.")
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
                    range_chars(source,ref)
                    if not any(ref.passage_id == own.passage_id and own.start <= ref.start and ref.end <= own.end for own in r.refs+r.context_refs):
                        errors.append(f"{r.id}: deliverable evidence must belong to its package or context.")
                except ValueError as exc:
                    errors.append(str(exc))
        for ref in r.context_refs:
            try:
                range_chars(source,ref)
            except ValueError as exc:
                errors.append(str(exc))
    for p in source.passages:
        if any(not ch.isspace() and i not in coverage[p.id] for i,ch in enumerate(p.text)):
            errors.append(f"Unclassified source text in {p.id}.")
    for d in rev.dependencies:
        if d.source not in ids or d.target not in ids or d.source == d.target:
            errors.append("Dependency must reference two different known requirement IDs.")
        if d.kind == "stated" and not d.refs:
            errors.append("Stated dependencies require source evidence.")
        for ref in d.refs:
            try:
                range_chars(source,ref)
            except ValueError as exc:
                errors.append(str(exc))
    from .layout import actionable_warnings, layout_review_errors
    if final and require_review: errors.extend(layout_review_errors(rev,source))
    if final and require_review and actionable_warnings(source) and not rev.extraction_acknowledged:
        errors.append("Review and acknowledge extraction warnings before approval.")
    return list(dict.fromkeys(errors))


def metrics(rev: Revision):
    from .allocation import totals
    assigned = [r for r in rev.requirements if r.category == "assignable" and (rev.format_version < 3 or r.scope == "required")]
    effort = totals if rev.format_version == 3 else lambda r: r.effort
    total = sum(effort(r) for r in assigned)
    loads = [{"member_id":m.id,"target":m.target,"estimated":round(100*sum(effort(r) for r in assigned if r.owner == m.id)/total,1) if total else 0,
              "count":sum(r.owner == m.id for r in assigned)} for m in rev.members]
    owners = {r.id:r.owner for r in assigned}
    handoffs = [d.model_dump() for d in rev.dependencies if owners.get(d.source) and owners.get(d.target) and owners[d.source] != owners[d.target]]
    positive = [m for m in rev.members if m.target > 0]
    empty = [m.name for m in positive if not any(r.owner == m.id for r in assigned)]
    issues = []
    if not assigned:
        issues.append("No assignable requirements identified. Review source categories before approving.")
    if len(assigned) < len(positive):
        issues.append("Fewer source requirements than positive-share members. An independent distribution may be impossible; do not invent subrequirements.")
    elif empty:
        issues.append("Positive-share members without work: " + ", ".join(empty))
    if rev.format_version == 3:
        from .allocation import totals, active
        for load in loads:
            own=[r for r in assigned if r.owner==load['member_id']]
            other=[r for r in assigned if r.owner!=load['member_id']]
            lo=sum(totals(r,'low') for r in own)
            hi=sum(totals(r,'high') for r in own)
            denom_lo=lo+sum(totals(r,'high') for r in other)
            denom_hi=hi+sum(totals(r,'low') for r in other)
            load.update(points=round(sum(totals(r) for r in own),2),low=round(100*lo/denom_lo,1) if denom_lo else 0,
                high=round(100*hi/denom_hi,1) if denom_hi else 0,
                optional_points=sum(totals(r) for r in rev.requirements if r.scope=='optional' and r.selected and r.owner==load['member_id']))
        assigned=[r for r in rev.requirements if active(r)]
        owners={r.id:r.owner for r in assigned}
        handoffs=[d.model_dump() for d in rev.dependencies if owners.get(d.source) and owners.get(d.target) and owners[d.source]!=owners[d.target]]
        if any(abs(w['estimated']-w['target'])>5.05 for w in loads):issues.append('Required-work shares exceed the 5 percentage-point tolerance. Review the allocation compromise.')
    return {"workloads":loads,"handoffs":handoffs,"unassigned":[r.id for r in assigned if not r.owner],
            "unresolved":[r.id for r in rev.requirements if r.needs_review or r.estimate_stale]+[i.id for i in rev.planning_issues if issue_blocks(i)],"compromises":issues}


def distribution_errors(rev):
    assigned = [r for r in rev.requirements if r.category == "assignable" and (rev.format_version < 3 or r.scope == "required")]
    positive = [m for m in rev.members if m.target > 0]
    if len(assigned) >= len(positive):
        return [f"{m.name} has a positive target but no work." for m in positive if not any(r.owner == m.id for r in assigned)]
    return []
