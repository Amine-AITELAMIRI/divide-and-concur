"""Catalog, independent review, and at most one targeted repair; durable checkpoints.

The flow is deliberately boring:

  1. Build the whole task catalog in one call.
  2. Check it locally and save a checkpoint.
  3. Ask for an independent verification pass against the source.
  4. If it still fails, spend exactly one repair, aimed at whatever the
     local checks complained about.
  5. Allocate locally and hand the revision back.

Every stage saves a checkpoint before anything is applied, so a timeout in
the middle of stage two never loses stage one's catalog.
"""
import asyncio
import json
import time

from .planning import (Plan, PlanPatch, CoverageRepair, CriteriaRepair, DependencyRepair,
                       apply_criteria_repair, payload, apply_patch,
                       apply_coverage_repair, resolve, normalize_classifications,
                       expand_source_selectors)


async def run_planning(*, pid, source, base, provider, details, operation, checkpoint,
                       store, parse, progress, finish, timeout, original_path=None):
    def save(data, errors):
        cid = store.checkpoint(pid, details['fingerprint'], data, errors)
        details['checkpoint_id'] = cid
        details.setdefault('checkpoint_ids', []).append(cid)
        return cid

    async def call(schema, instruction, data, stage, label=None):
        # Verification repeats the same paragraph many times. Reuse the block
        # selectors the plan already has instead of resending the text.
        semantic = (getattr(provider, 'semantic_plan_protocol', False)
                    and schema in (Plan, PlanPatch))
        # The semantic adapter builds its own compact snapshot and wording
        # questions below. Do not resolve and compact that same plan twice.
        if 'plan' in data and not semantic:
            from .source_interpretation import questions as wording_questions
            review_rev, _ = resolve(Plan.model_validate(data['plan']), source, base, assign=False)
            data = {**data, 'wording_questions': wording_questions(review_rev, source)}

            from .planning import compact_source_selectors
            compacted = compact_source_selectors(Plan.model_validate(data['plan']), source)
            data = {**data, 'plan': compacted.model_dump()}

        # If the organizer saved an edit while this was queued, stop now
        # rather than spend a request on a stale base.
        current = store.get(pid)
        if current['current_revision'] != details['base_revision']:
            raise ValueError('Project changed during planning. No further request was sent.')

        details['stage_started_epoch'] = time.time()
        details['stage_deadline_seconds'] = timeout
        details.pop('stream', None)
        details['stage_number'] = stage

        if label:
            progress(label)
        elif stage == 1:
            progress('1/2 · Building task catalog and scores')
        else:
            progress('2/2 · Verifying source, scope and scores')

        started = time.monotonic()
        entry = {'stage': stage, 'status': 'running'}
        details.setdefault('stages', []).append(entry)
        selection_repair = None

        try:
            async with asyncio.timeout(timeout):
                if semantic:
                    result = await _semantic_call(
                        schema, instruction, data, source, base, provider, details,
                        parse, entry)
                    if result is _SELECTION_REPAIR:
                        selection_repair = entry['_repair']
                    else:
                        entry['status'] = 'completed'
                        return result
                elif (getattr(provider, 'source_ledger_protocol', False)
                      and schema in (Plan, PlanPatch)):
                    from .source_ledger import schema_for, convert, INSTRUCTION
                    response = await parse(
                        schema_for(source, schema is PlanPatch), instruction + '\n' + INSTRUCTION, data)
                    previous = None
                    if schema is PlanPatch:
                        previous = Plan.model_validate(data['plan'])
                    result = convert(response, source, previous)
                else:
                    result = await parse(schema, instruction, data)

            entry['status'] = 'invalid_selection' if selection_repair else 'completed'
            if not selection_repair:
                return result

        except BaseException:
            entry['status'] = 'failed'
            raise
        finally:
            entry['elapsed_seconds'] = round(time.monotonic() - started, 3)
            entry['usage'] = getattr(provider, 'last_usage', None)
            if 'stream' in details:
                entry['stream'] = dict(details['stream'])
            # Internal only; the raw response is already in the checkpoint.
            entry.pop('_repair', None)

        # Spend the same single repair allowance that verification gets. The
        # invalid selection is never remapped by hand.
        raw, error = selection_repair
        details['automatic_repair_attempted'] = True
        details['selection_repair_checkpoint_id'] = store.checkpoint(
            pid, details['fingerprint'], {'stage': 0, 'semantic_plan': raw}, [error])

        repair_data = {
            **data,
            'semantic_response_to_correct': raw,
            'validation_errors': [error],
            'correction_instruction': (
                'Correct the invalid selections in semantic_response_to_correct using the '
                'original source. Return the COMPLETE corrected snapshot, preserving correct '
                'work and every valid handoff.'),
        }
        return await call(schema, instruction, repair_data, stage,
                          'Repairing invalid prerequisite selections')

    data = payload(source)

    if original_path:
        from .source_context import visual_pages
        images = await asyncio.to_thread(visual_pages, source, original_path)
        if images:
            data['_page_images'] = images
            data['visual_review_pages'] = [p['page'] for p in images]
            details['visual_review_pages'] = data['visual_review_pages']

    def check(plan):
        """Local checks that have to pass before the plan is worth anything."""
        from .source_review import source_checks
        from .models import issue_blocks

        rev, errors = resolve(plan, source, base, assign=False)

        # Source completeness belongs to generation, not to a surprise after
        # saving. Both kinds of error come back together so a structural
        # defect cannot hide the semantic findings until the repair is spent.
        for issue in source_checks(rev, source):
            if issue_blocks(issue):
                errors.append(issue.message)

        if getattr(provider, 'source_ledger_protocol', False):
            from .source_ledger import completion_errors
            errors += completion_errors(plan)

        expected = set(data.get('visual_review_pages', []))
        observed = set()
        for review in plan.visual_reviews:
            observed.add(review.page)

        if observed - expected:
            errors.append('Visual review names a page that was not attached.')
        if expected - observed:
            errors.append('Inspect attached original pages and return visual_reviews for: '
                          + str(sorted(expected - observed)))
        if len(observed) != len(plan.visual_reviews):
            errors.append('Return exactly one visual review per attached page.')

        findings = {}
        for finding in data['layout_findings']:
            if finding['page'] in expected:
                findings[finding['id']] = finding

        assessed = set()
        for review in plan.visual_reviews:
            for assessment in review.finding_assessments:
                fid = assessment.finding_id
                if fid not in findings or findings[fid]['page'] != review.page:
                    errors.append(
                        'Visual assessment references an unknown finding or wrong page: ' + fid)
                elif fid in assessed:
                    errors.append('Duplicate visual finding assessment: ' + fid)
                assessed.add(fid)

        for fid in sorted(set(findings) - assessed):
            errors.append('Inspect the original and assess this layout finding explicitly: ' + fid)

        if getattr(provider, 'source_ledger_protocol', False):
            for issue in plan.issues:
                if issue.allocation_impact is None or not issue.impact_reason.strip():
                    errors.append(
                        issue.id + ': explain whether this prevents assigning work or is an '
                        'advisory execution question.')
                if issue.severity == 'blocking' and issue.allocation_impact == 'advisory':
                    errors.append(
                        issue.id + ': advisory allocation impact conflicts with blocking severity.')

        return rev, list(dict.fromkeys(errors))

    def wording_targets(plan, errors):
        """Only treat the dataset-wording findings as wording targets.

        If the error list contains anything else, a wording repair would not
        be enough and the full patch path is the right one.
        """
        from .source_review import source_checks

        rev, _ = resolve(plan, source, base, assign=False)
        findings = [i for i in source_checks(rev, source) if i.id.startswith('local-dataset-')]
        if not errors or set(errors) != set(i.message for i in findings):
            return []

        targets = set()
        for issue in findings:
            for task_id in issue.task_ids:
                targets.add(task_id)
        return sorted(targets)

    def only_handoffs(plan, errors):
        from .source_ledger import completion_errors

        if not errors:
            return False
        if set(errors) != set(completion_errors(plan)):
            return False
        for error in errors:
            if 'blocking artifact dependency is missing' not in error:
                return False
        return True

    async def repair_handoffs(plan, errors, stage):
        repair = await call(
            DependencyRepair,
            'Repair ONLY the dependency graph against the listed completion reviews and source '
            'evidence. Return the full resulting dependencies, preserving existing valid edges '
            'and adding the missing blocking artifact handoffs. Optional-package prerequisites '
            'are conditional on selecting that package. Do not change tasks, IDs, source '
            'classifications, scores or completion reviews.',
            {**data, 'plan': plan.model_dump(), 'validation_errors': errors},
            stage, 'Repairing task handoffs')
        save({'stage': stage, 'plan': plan.model_dump(), 'dependency_patch': repair.model_dump()},
             ['Dependency repair application pending'])
        return plan.model_copy(update={'dependencies': repair.dependencies}, deep=True), repair

    async def repair_wording(plan, errors, targets, stage):
        affected = []
        for package in plan.packages:
            for task in package.tasks:
                if task.id in targets:
                    affected.append(task.model_dump())

        repair = await call(
            CriteriaRepair,
            'Clarify only the acceptance-criterion wording for the listed tasks against the '
            'source. Return each affected task exactly once, with ALL its criterion texts in '
            'unchanged order and count. Explicitly name the correct dataset for each classifier '
            'and regressor using the global source instructions. Preserve all other requirements, '
            'settings and scope. Do not invent experiments or alter quotations. The application '
            'preserves all existing source references, IDs, packages, scores and dependencies.',
            {**data, 'affected_tasks': affected, 'validation_errors': errors},
            stage, 'Clarifying dataset scope')
        save({'stage': stage, 'plan': plan.model_dump(), 'criteria_patch': repair.model_dump()},
             ['Criteria repair application pending'])
        return apply_criteria_repair(plan, repair, targets), repair

    # ---- stage 1: catalog ------------------------------------------------

    if checkpoint:
        saved = checkpoint['data']
        plan = Plan.model_validate(saved['plan'])
        details['checkpoint_id'] = checkpoint['id']
        details['resume_available'] = saved['stage'] == 1
        if operation == 'resume' and saved['stage'] != 1:
            raise ValueError('This checkpoint needs repair, not resume.')
    else:
        plan = await call(
            Plan,
            'Build an unallocated evidence-backed plan. Include concrete acceptance criteria and '
            'five-component scores for every task. Use the supplied rubric; no owners or target '
            'shares.',
            data, 1)
        plan = normalize_classifications(expand_source_selectors(plan, source))
        cid = save({'stage': 1, 'plan': plan.model_dump()}, ['Verification pending'])
        details['resume_available'] = True
        progress('Task catalog checkpoint saved')

    _, pre_errors = check(plan)
    details['validation_errors'] = pre_errors

    pending = json.dumps(pre_errors or ['Verification pending'])
    with store.connect() as conn:
        conn.execute('UPDATE checkpoints SET errors=? WHERE id=?', (pending, details['checkpoint_id']))

    application_errors = []

    missing = set()
    for passage in source.passages:
        if f'Unclassified source text in {passage.id}.' in pre_errors:
            missing.add(passage.id)
    targets = wording_targets(plan, pre_errors)

    # ---- stage 2 ---------------------------------------------------------

    if operation == 'repair' and only_handoffs(plan, pre_errors):
        plan, patch = await repair_handoffs(plan, pre_errors, 2)
    elif operation == 'repair' and targets:
        plan, patch = await repair_wording(plan, pre_errors, targets, 2)
    elif operation == 'repair' and pre_errors and len(missing) == len(pre_errors):
        # Every error is "this passage is unclassified", so the fix is
        # purely bookkeeping and does not need the whole patch contract.
        details['repair_version'] = 'source-coverage-1'
        classifications = [c.model_dump() for c in plan.classifications]
        patch = await call(
            CoverageRepair,
            'Repair ONLY the listed uncovered passages. Assign each to its appropriate existing '
            'source classification, using the full source for context. Add each missing ID '
            'exactly once. Preserve every task, score, dependency, criterion and existing '
            'classification. Do not invent context for missing instructions. Return only '
            'additions and a short summary.',
            {**data, 'missing_passage_ids': sorted(missing), 'classifications': classifications},
            2, 'Repairing missing source coverage')
        save({'stage': 2, 'plan': plan.model_dump(), 'coverage_patch': patch.model_dump()},
             ['Coverage repair application pending'])
        plan = apply_coverage_repair(plan, patch, missing)
    else:
        patch = await call(
            PlanPatch,
            'Check the entire task catalog against the source and fix EVERY listed validation '
            'error. Correct omissions, evidence IDs, unclear acceptance criteria, duplicated '
            'supporting work, unrealistic scores, missing source-requested integration and '
            'handoff artifacts; remove rule-only submission tasks rather than scoring shared '
            'instructions. Preserve correct records and their IDs. Return complete replacements '
            'only for affected packages/classifications, IDs removed, and full resulting '
            'dependencies, unresolved issues, assumptions, plus a concise check summary. '
            'Patch rules: upsert_packages contains complete sibling packages, never a package '
            'nested inside another package tasks list. Task IDs must be globally unique and '
            'distinct from package IDs. When moving a task, update both old and new packages; '
            'never leave the old copy behind. When renaming/removing an ID, update every '
            'referring dependency, classification and issue and explicitly remove obsolete '
            'records. '
            'Every source passage must have exactly one classification; correct overlaps on '
            'both affected classifications and retain every continuation and table header. Task '
            'evidence may overlap. If the assignment requires one of several implementations, '
            'represent the required choice as one package with criteria describing the '
            'permitted options, not multiple mandatory implementations or no selected '
            'implementation. Estimate the effort of one implementation. Optional bonus tasks '
            'remain separate. Do not invent answers to ambiguous requirements. Do not assign '
            'owners.',
            {**data, 'plan': plan.model_dump(), 'validation_errors': pre_errors}, 2)
        save({'stage': 2, 'plan': plan.model_dump(), 'patch': patch.model_dump()},
             ['Patch application pending'])
        try:
            merged = apply_patch(plan, patch)
            plan = normalize_classifications(expand_source_selectors(merged, source))
        except ValueError as exc:
            application_errors = [str(exc)]

    details['resume_available'] = False
    details['verification_summary'] = patch.summary

    cid = save(
        {'stage': 2, 'plan': plan.model_dump(), 'verification_summary': patch.summary},
        ['Validation pending'])

    _, remaining = check(plan)
    remaining += application_errors
    details['validation_errors'] = remaining
    with store.connect() as conn:
        conn.execute('UPDATE checkpoints SET errors=? WHERE id=?',
                     (json.dumps(remaining), cid))

    # ---- stage 3: one automatic repair, only on a fresh generate --------

    if remaining and operation in ('generate', 'resume') and not details.get('automatic_repair_attempted'):
        # The app can name the problem, so it should not hand the user a
        # repair button for something it can fix itself.
        details['automatic_repair_attempted'] = True

        missing = set()
        for passage in source.passages:
            if f'Unclassified source text in {passage.id}.' in remaining:
                missing.add(passage.id)
        targets = wording_targets(plan, remaining)

        if only_handoffs(plan, remaining):
            plan, repair = await repair_handoffs(plan, remaining, 3)
        elif targets:
            plan, repair = await repair_wording(plan, remaining, targets, 3)
        elif missing and len(missing) == len(remaining):
            classifications = [c.model_dump() for c in plan.classifications]
            repair = await call(
                CoverageRepair,
                'Assign only the listed uncovered source IDs to the correct existing '
                'classifications. Preserve tasks, scores and all other records. Use source '
                'context; do not hide requirements as background.',
                {**data, 'missing_passage_ids': sorted(missing),
                 'classifications': classifications},
                3, 'Repairing remaining source coverage')
            plan = apply_coverage_repair(plan, repair, missing)
        else:
            repair = await call(
                PlanPatch,
                'Targeted final repair. Fix the listed structural/source-completeness failures '
                'against the original. Return complete replacements ONLY for affected '
                'packages/classifications, and preserve every correct record and score. Moving '
                'a task requires updating both packages. Include whole continuation lines and '
                'source-linked criteria; required code/example context is not extra '
                'implementation. Keep shared rules shared and optional tasks optional. Do not '
                'dismiss missing work as context. Full resulting dependencies, issues, '
                'assumptions and visual_reviews are required. Genuine unresolved '
                'interpretations remain specific review issues, not fabricated answers.',
                {**data, 'plan': plan.model_dump(), 'validation_errors': remaining}, 3,
                'Repairing remaining source and task findings')
            save({'stage': 3, 'plan': plan.model_dump(), 'patch': repair.model_dump()},
                 ['Final repair application pending'])
            try:
                merged = apply_patch(plan, repair)
                plan = normalize_classifications(expand_source_selectors(merged, source))
                application_errors = []
            except ValueError as exc:
                application_errors = [str(exc)]

        details['repair_summary'] = repair.summary
        cid = save({
            'stage': 3,
            'plan': plan.model_dump(),
            'verification_summary': patch.summary,
            'repair_summary': repair.summary,
        }, ['Validation pending'])

    # ---- allocation ------------------------------------------------------

    progress('Validating evidence and allocating fixed scores locally')

    # The checks resolve refs and touch the PDF, so keep them off the loop.
    rev, errors = await asyncio.to_thread(check, plan)
    errors += application_errors

    if not errors:
        # Allocation runs only after the catalog and every score are final.
        rev, errors = await asyncio.to_thread(resolve, plan, source, base)

    with store.connect() as conn:
        conn.execute('UPDATE checkpoints SET errors=? WHERE id=?',
                     (json.dumps(errors), cid))
    details['validation_errors'] = errors

    if errors:
        finish('failed', 'Repair draft available',
               'Verified plan failed local checks. The saved project is intact.')
        return

    if checkpoint and checkpoint['data'].get('verification_summary'):
        rev.notes.append('Prior planning check: ' + checkpoint['data']['verification_summary'])
    rev.notes.append('Planning check: ' + patch.summary)
    finish('completed', 'Scored proposal ready for human review', revision=rev)


# Sentinel used to tell the semantic branch "this needs the repair call".
_SELECTION_REPAIR = object()


async def _semantic_call(schema, instruction, data, source, base, provider, details, parse, entry):
    """The semantic-plan protocol. Returns a result, or the repair sentinel."""
    from .semantic_plan import (schema_for, convert, request_data, compact_request,
                                INSTRUCTION, registry, SemanticReferenceError)
    from .semantic_review import (review_schema, apply_review, snapshot,
                                   INSTRUCTION as REVIEW_INSTRUCTION)

    if schema is PlanPatch:
        previous = Plan.model_validate(data['plan'])
    else:
        previous = None

    semantic_data = compact_request(request_data(data, source), source)
    sparse = previous is not None
    questions = []

    if sparse:
        from .source_interpretation import questions as wording_questions
        review_rev, _ = resolve(previous, source, base, assign=False)
        questions = wording_questions(review_rev, source)

        selectors, _ = registry(source)
        indices = {}
        for i, passage_id in enumerate(selectors):
            indices[passage_id] = i

        # Which of the questioned passages a criterion already cites, so the
        # model does not add a second deliverable just to attach a source.
        cited = set()
        for package in review_rev.requirements:
            if package.category != 'assignable' or not package.selected:
                continue
            for task in package.tasks:
                for criterion in task.criteria:
                    for ref in criterion.refs:
                        cited.add(ref.passage_id)

        entries = []
        for i, question in enumerate(questions):
            already = []
            for passage_id in question['passage_ids']:
                if passage_id in cited:
                    already.append(indices[passage_id])
            sources = [indices[passage_id] for passage_id in question['passage_ids']]
            context = [indices[passage_id] for passage_id in question['context_ids']]
            entries.append(dict(
                question=f'q{i}',
                message=question['message'],
                already_cited_by_criteria=already,
                sources=sources,
                context_sources=context,
            ))
        semantic_data['wording_questions'] = entries
        semantic_data.pop('plan', None)
        semantic_data['current_plan'] = snapshot(previous, source, include_ids=True)

    if 'semantic_response_to_correct' in semantic_data:
        # The invalid snapshot already contains the whole catalog. Keep the
        # previous internal plan so application stays atomic, but do not send
        # both versions to the model.
        semantic_data.pop('plan', None)
        entry['kind'] = 'selection_repair'

    if schema is Plan:
        purpose = ('Understand the entire assignment and propose coherent unallocated work '
                   'groups with source-backed criteria and fixed effort estimates.')
    else:
        purpose = ('Independently verify the ENTIRE current plan against the full original '
                   'source. Correct every listed validation finding and any omitted work or '
                   'missing prerequisite. Preserve correct groups, tasks, criteria and scores. '
                   'Return ALL groups, including unchanged ones, and all source categories. Do '
                   'not return only the affected groups. A bonus or rubric label is not itself '
                   'a new deliverable.')

    if 'semantic_response_to_correct' in semantic_data:
        purpose += (' Correct the supplied semantic_response_to_correct against every '
                    'validation_error, preserving correct work, scores and handoffs. Return the '
                    'complete snapshot. Each prerequisite work_group must name the exact title '
                    'of a different returned work group.')

    pages = data.get('visual_review_pages', [])
    if sparse:
        contract = review_schema(source, previous, pages, questions)
        prompt = REVIEW_INSTRUCTION
    else:
        contract = schema_for(source, pages)
        prompt = purpose + '\n' + INSTRUCTION

    if sparse and 'semantic_response_to_correct' in semantic_data:
        prompt += (' Correct the invalid edit response in semantic_response_to_correct using '
                   'validation_errors. Return only the corrected edits, preserving unrelated '
                   'records.')

    response = await parse(contract, prompt, semantic_data)

    try:
        if sparse:
            return apply_review(response, source, previous, questions, base)
        return convert(response, source)
    except SemanticReferenceError as exc:
        # One repair, then it is fatal. Never remap by hand.
        if details.get('automatic_repair_attempted'):
            raise
        entry['_repair'] = (response.model_dump(mode='json', by_alias=True), str(exc))
        return _SELECTION_REPAIR
