"""Assigns work packages to team members.

Nothing in here calls the AI provider. The scores are already fixed by the
time we get here, so the allocator is just a search over which member gets
which package. Kept deterministic on purpose: same revision in, same split out.
"""
from itertools import product
from collections import Counter
import math

TOLERANCE = 5


def active(requirement):
    """A package counts toward the split only if it is real, assignable work."""
    if requirement.category != 'assignable':
        return False
    return requirement.scope == 'required' or requirement.selected


def totals(requirement, level='likely'):
    """Likely effort for a package, or the low/high end of the estimate range."""
    if requirement.category != 'assignable':
        return 0
    if not requirement.tasks:
        return requirement.effort
    total = 0
    for task in requirement.tasks:
        total += task.scores.total(level)
    return total


def _prepare(revision):
    """Copy the revision and pull out the parts the search needs."""
    rev = revision.model_copy(deep=True)

    required = []
    for requirement in rev.requirements:
        if requirement.category == 'assignable' and requirement.scope == 'required':
            required.append(requirement)
    required.sort(key=lambda r: r.id)

    members = []
    for member in rev.members:
        if member.target > 0:
            members.append(member)
    members.sort(key=lambda m: m.id)

    return rev, required, members


def _objective_factory(required, members, weights, edges, total):
    """Build the scoring function the search minimises.

    Order of preference:
      1. every member gets at least one package, and shares stay inside 5 points
      2. fewest handoffs between members
      3. no single member receiving all the handoffs
      4. smallest worst-case deviation, then smallest total deviation
    If the tolerance cannot be met we stop caring about handoffs and just get
    as close to the target shares as we can.
    """
    ids = [r.id for r in required]
    member_ids = [m.id for m in members]

    def objective(assignment):
        owners = {}
        for index in range(len(ids)):
            owners[ids[index]] = assignment[index]

        loads = Counter()
        for index in range(len(assignment)):
            loads[assignment[index]] += weights[index]

        deviations = []
        for member in members:
            share = 100 * loads[member.id] / total
            deviations.append(abs(share - member.target))

        cross = []
        for source, target in edges:
            if owners.get(source) != owners.get(target):
                cross.append((source, target))

        incoming = Counter()
        for _, target in cross:
            incoming[owners[target]] += 1
        worst_incoming = max(incoming.values(), default=0)

        # A member with a positive share and zero packages is a bad split,
        # but only count it when there are enough packages to go around.
        empty = 0
        if len(required) >= len(members):
            for member_id in member_ids:
                if loads[member_id] == 0:
                    empty += 1

        maxdev = round(max(deviations), 8)
        sumdev = round(sum(deviations), 8)
        feasible = maxdev <= TOLERANCE + 1e-8 and empty == 0

        if feasible:
            values = (len(cross), worst_incoming, maxdev, sumdev)
        else:
            values = (empty, maxdev, sumdev, len(cross), worst_incoming)

        # The assignment tuple at the end keeps ties stable between runs.
        return (0 if feasible else 1,) + values + (tuple(assignment),)

    return objective


def _exhaustive(choices, objective):
    best = None
    for candidate in product(*choices):
        if best is None or objective(candidate) < objective(best):
            best = candidate
    return best


def _beam_search(choices, weights, members, edges, ids, objective, width=512):
    """Fallback for big teams: keep the best partial splits at each step."""
    beam = [()]

    for index in range(len(choices)):
        options = choices[index]
        grown = []
        for partial in beam:
            for member_id in options:
                grown.append(partial + (member_id,))

        def partial_key(assignment):
            loads = Counter()
            for i in range(len(assignment)):
                loads[assignment[i]] += weights[i]

            done = sum(weights[:len(assignment)])
            if done:
                worst = 0
                for member in members:
                    share = 100 * loads[member.id] / done
                    if abs(share - member.target) > worst:
                        worst = abs(share - member.target)
            else:
                worst = 0

            owners = {}
            for i in range(len(assignment)):
                owners[ids[i]] = assignment[i]

            cross = 0
            for source, target in edges:
                if source in owners and target in owners and owners[source] != owners[target]:
                    cross += 1

            return (worst, cross, assignment)

        grown.sort(key=partial_key)
        beam = grown[:width]

    best = None
    for candidate in beam:
        if best is None or objective(candidate) < objective(best):
            best = candidate
    return best


def _refine(best, choices, objective):
    """Small local search after the beam: swap or move one package at a time."""
    while True:
        previous = best
        candidates = [best]

        for i in range(len(best)):
            for member_id in choices[i]:
                moved = best[:i] + (member_id,) + best[i + 1:]
                candidates.append(moved)

            for j in range(i + 1, len(best)):
                if best[j] in choices[i] and best[i] in choices[j]:
                    swapped = list(best)
                    swapped[i], swapped[j] = swapped[j], swapped[i]
                    candidates.append(tuple(swapped))

        best = candidates[0]
        for candidate in candidates[1:]:
            if objective(candidate) < objective(best):
                best = candidate

        if best == previous:
            return best


def allocate(revision):
    from .workload_policy import shared_only_task_errors

    errors = shared_only_task_errors(revision)
    if errors:
        raise ValueError('\n'.join(errors))

    rev, required, members = _prepare(revision)
    member_ids = [m.id for m in members]

    if not members or not required:
        raise ValueError('Allocation needs required work and positive-share members.')

    # Who is allowed to own each required package.
    choices = []
    for requirement in required:
        if requirement.owner_locked:
            if requirement.owner not in member_ids:
                raise ValueError(f'{requirement.id}: locked owner must have a positive target share.')
            choices.append([requirement.owner])
        else:
            choices.append(member_ids)

    weights = []
    for requirement in required:
        weights.append(totals(requirement))
    total = sum(weights)
    if total <= 0:
        raise ValueError('Required effort must be positive.')

    ids = [r.id for r in required]
    edges = set()
    for dependency in rev.dependencies:
        if dependency.source in ids and dependency.target in ids:
            edges.add((dependency.source, dependency.target))

    objective = _objective_factory(required, members, weights, edges, total)

    # Exhaustive search is fine for normal team sizes. Teams with many members
    # and many packages blow up factorially, so fall back to a beam search.
    count = 1
    for options in choices:
        count *= len(options)

    if count <= 100000:
        best = _exhaustive(choices, objective)
        method = 'exhaustive'
    else:
        best = _beam_search(choices, weights, members, edges, ids, objective)
        method = 'beam-512 with local refinement'
        best = _refine(best, choices, objective)

    for index in range(len(required)):
        required[index].owner = best[index]
        required[index].effort = totals(required[index])

    _place_optional(rev, members, member_ids)

    # Report what the search actually achieved.
    owners = {}
    for index in range(len(ids)):
        owners[ids[index]] = best[index]

    cross = []
    for source, target in edges:
        if owners[source] != owners[target]:
            cross.append((source, target))

    incoming = Counter()
    for _, target in cross:
        incoming[owners[target]] += 1

    within = objective(best)[0] == 0
    if within:
        explanation = ('Fixed likely scores; within 5 percentage points, minimize handoffs, '
                       'then incoming handoff concentration, then deviation.')
    else:
        explanation = ('No allocation within tolerance was found. Closest share fit takes '
                       'priority; review the compromise.')

    rev.allocation = {
        'method': method,
        'optimal': count <= 100000,
        'eligible_assignments': count,
        'tolerance_points': TOLERANCE,
        'within_tolerance': within,
        'handoffs': len(cross),
        'max_incoming_handoffs': max(incoming.values(), default=0),
        'explanation': explanation,
        'stale': False,
    }
    return rev


def _place_optional(rev, members, member_ids):
    """Optional packages never change the required split.

    They only get a suggested owner so the board is not half empty. I put them
    where they add the least extra load and, if possible, next to work they
    depend on.
    """
    optional = []
    for requirement in rev.requirements:
        if requirement.category == 'assignable' and requirement.scope == 'optional':
            optional.append(requirement)
    optional.sort(key=lambda r: r.id)

    for requirement in optional:
        if not requirement.selected:
            requirement.owner = None
            continue

        if requirement.owner_locked:
            if requirement.owner not in member_ids:
                raise ValueError(f'{requirement.id}: locked owner must have a positive target share.')
            continue

        neighbours = set()
        for dependency in rev.dependencies:
            if requirement.id == dependency.source:
                neighbours.add(dependency.target)
            elif requirement.id == dependency.target:
                neighbours.add(dependency.source)

        best_member = None
        best_key = None
        for member in members:
            # Prefer members who already own something this package talks to.
            away = 0
            for other in rev.requirements:
                if other.id in neighbours and other.owner != member.id:
                    away += 1

            load = 0
            for other in rev.requirements:
                if active(other) and other.owner == member.id and other.id != requirement.id:
                    load += totals(other)

            key = (away, (load + totals(requirement)) / member.target, member.id)
            if best_key is None or key < best_key:
                best_key = key
                best_member = member

        requirement.owner = best_member.id
