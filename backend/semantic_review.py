"""Sparse, atomic review edits. Omitted work stays in code, never in model output."""
from typing import Literal, get_args
from pydantic import Field, create_model
from .models import Record
from .semantic_plan import registry, schema_for, convert, SemanticReferenceError, CHOICE_INSTRUCTION
from .planning import compact_source_selectors, SHARED_WORK_INSTRUCTION

INSTRUCTION='''Independently review the ENTIRE assignment and current_plan, including every attached original page. Return ONLY precise corrections using SemanticReview. Empty edit arrays and null fields preserve existing records exactly; never repeat unchanged tasks or scores. You select existing IDs supplied by code, never create IDs. New tasks/groups have no ID fields. All task updates are partial: null means unchanged; non-null sources or criteria replace that field completely. Keep unchanged criteria when replacing a criterion list. Category edits select the source BLOCK selector, not a line selector. A null visual page confirms you independently inspected its original image and agree with the existing assessment; return a full page assessment only when correcting it. Null issues/assumptions preserve them; [] deliberately clears them. Reassess substantive issues rather than dismissing them to pass checks. Fix every validation finding and omitted obligation, retaining source evidence and required handoffs. Do not return a full catalog. Preserve correct scores; score changes need an actual scope/estimate correction, with rationale phrases at most 100 characters. Optional work stays optional. A rubric label is not a new deliverable. Removing/moving a task or group requires repairing affected prerequisites and evidence, without changing unrelated work. Code resolves named prerequisites and generates identities for additions.'''


INSTRUCTION += """ WORDING QUESTIONS: These are uncertain keyword signals, NOT confirmed errors. For each wording_questions item (q0, q1, ... in order), read the whole paragraph/list item, neighboring source, table row/header context and original page. Return an evidence-cited wording_reviews entry assessing the resulting corrected plan. Select requirement_sources for the passages that actually request work within the questioned paragraph, excluding explanatory examples/labels. Keep all operative continuation lines, numeric settings and requested outputs. Shared context can explain a requirement without itself being a deliverable. Use covered only when source-linked criteria cover every selected operative requirement passage. Check already_cited_by_criteria: when an operative selector is absent, add that original source selector to the relevant existing criterion in this same correction. Do not invent an additional deliverable just to attach a source. Preserve descriptive overviews as context; marking a block required without citing it in a task creates an invalid plan; use not_requirement for descriptive prose, examples, labels or shared constraints that request no separate deliverable, explaining why and returning empty requirement_sources. Covered/missing decisions require nonempty requirement_sources. Use missing for a confirmed omitted obligation that remains unfixed, which blocks approval and triggers the existing bounded repair. Prefer correcting the task in this same response and marking covered. Use uncertain when the source interpretation remains genuinely ambiguous; give a concise question for the organizer. Uncertainty becomes a visible advisory, never silently accepted as covered. Never dismiss an actual missing deliverable to pass checks. Do not create answers to coursework. Evidence is an integer line selector from the supplied source registry, restricted to each question's context. Every question needs an explicit decision, even if no task edits are needed."""


INSTRUCTION += CHOICE_INSTRUCTION + SHARED_WORK_INSTRUCTION


def snapshot(plan,source,include_ids=False):
    """Compact reversible wire view of a canonical plan, with text stored once."""
    plan=compact_source_selectors(plan,source)
    selectors,blocks=registry(source)
    indices={s:i for i,s in enumerate(selectors)}
    def refs(ids):return [indices[s] for s in ids]
    titles={p.id:p.title for p in plan.packages}
    packages=[]
    for p in plan.packages:
        tasks=[]
        for t in p.tasks:
            value=t.model_dump()
            value.pop('id')
            value['sources']=refs(value.pop('passage_ids'))
            for c in value['criteria']:c['sources']=refs(c.pop('passage_ids'))
            if include_ids:value['id']=t.id
            tasks.append(value)
        q={k:getattr(p,k) for k in ('title','description','scope','alternative_group','inseparable')}
        q['tasks']=tasks
        q['prerequisites']=[dict(work_group=titles[e.source],sources=refs(e.passage_ids),**{k:getattr(e,k) for k in ('blocking','kind','explanation','artifact')}) for e in plan.dependencies if e.target==p.id]
        q['completion_explanation']=next((r.explanation for r in plan.completion_reviews if r.package_id==p.id),'No external prerequisite declared.')
        if include_ids:q['id']=p.id
        packages.append(q)
    # Accountable task links are derived on compilation, not repeated in review.
    from .planning import expand_source_selectors
    expanded=expand_source_selectors(plan,source)
    categories={pid:c.category for c in expanded.classifications for pid in c.passage_ids}
    source_categories={}
    for u in blocks:
        values={categories[pid] for pid in u['passage_ids']}
        if len(values)!=1:raise SemanticReferenceError('Cannot compact mixed source-block categories.')
        source_categories[str(indices[u['id']])]=values.pop()
    issues=[dict(sources=refs(i.passage_ids),**i.model_dump(exclude={'id','task_ids','passage_ids'})) for i in plan.issues]
    visuals={str(v.page):dict(observation=v.observation,needs_review=v.needs_review,finding_assessments={a.finding_id:a.model_dump(exclude={'finding_id'}) for a in v.finding_assessments}) for v in plan.visual_reviews}
    return dict(packages=packages,source_categories=source_categories,issues=issues,assumptions=plan.assumptions,visual_reviews=visuals,summary='')


def review_schema(source,plan,visual_pages=(),questions=()):
    full=schema_for(source,visual_pages)
    Package=get_args(full.model_fields['packages'].annotation)[0]
    Task=get_args(Package.model_fields['tasks'].annotation)[0]
    def model(name,**fields):return create_model(name,__base__=Record,__module__='backend.planning',**fields)
    PackageID=Literal[tuple(p.id for p in plan.packages)]
    TaskID=Literal[tuple(t.id for p in plan.packages for t in p.tasks)]
    task_update=model('TaskCorrection',task_id=(TaskID,...),**{k:(f.annotation|None,...) for k,f in Task.model_fields.items()})
    options=model('GroupOptions',scope=(Literal['required','optional'],...),alternative_group=(str|None,...),inseparable=(bool,...))
    group_update=model('GroupCorrection',package_id=(PackageID,...),title=(str|None,...),description=(str|None,...),options=(options|None,...),
        prerequisites=(Package.model_fields['prerequisites'].annotation|None,...),completion_explanation=(str|None,...))
    selectors,blocks=registry(source)
    category=model('CategoryCorrection',source=(Literal[tuple(selectors.index(u['id']) for u in blocks)],...),category=(Literal['required','optional','shared','context'],...))
    add_task=model('AdditionalTask',package_id=(PackageID,...),task=(Task,...))
    move=model('TaskMove',task_id=(TaskID,...),package_id=(PackageID,...))
    visuals=full.model_fields['visual_reviews'].annotation
    visual_update=model('VisualCorrections',**{k:(f.annotation|None,Field(alias=f.alias)) for k,f in visuals.model_fields.items()})
    wording_fields={}
    for i,q in enumerate(questions):
        evidence_indices=[j for j,value in enumerate(selectors) if value in q['context_ids']]
        assessment=model('WordingAssessment'+str(i),outcome=(Literal['covered','not_requirement','uncertain','missing'],...),
            reason=(str,Field(min_length=1,max_length=1000)),evidence=(list[Literal[tuple(evidence_indices)]],Field(min_length=1)),
            requirement_sources=(list[Literal[tuple(selectors.index(pid) for pid in q['passage_ids'])]],...))
        wording_fields['q'+str(i)]=(assessment,...)
    wording=model('WordingReviews',**wording_fields)
    return model('SemanticReview',wording_reviews=(wording,...),task_updates=(list[task_update],...),package_updates=(list[group_update],...),
        add_packages=(list[Package],...),add_tasks=(list[add_task],...),move_tasks=(list[move],...),remove_tasks=(list[TaskID],...),remove_packages=(list[PackageID],...),
        category_updates=(list[category],...),visual_reviews=(visual_update,...),issues=(full.model_fields['issues'].annotation|None,...),
        assumptions=(list[str]|None,...),summary=(str,...))


def apply_review(response,source,plan,questions=(),base=None):
    from pydantic import ValidationError
    try:return _apply_review(response,source,plan,questions,base)
    except ValidationError as exc:
        errors=['.'.join(map(str,e['loc']))+': '+e['msg'] for e in exc.errors(include_input=False,include_url=False)]
        raise SemanticReferenceError('Invalid correction: '+'; '.join(errors)) from exc


def _apply_review(response,source,plan,questions=(),base=None):
    """Validate all operations before compiling; caller persists only on success."""
    delta=response.model_dump(by_alias=True)
    raw=snapshot(plan,source)
    groups={p.id:q for p,q in zip(plan.packages,raw['packages'])}
    task_ids={id(q):[t.id for t in p.tasks] for p,q in zip(plan.packages,raw['packages'])}
    tasks={t.id:v for p,q in zip(plan.packages,raw['packages']) for t,v in zip(p.tasks,q['tasks'])}
    def unique(values,label):
        if len(values)!=len(set(values)):raise SemanticReferenceError(f'Duplicate {label} correction.')
    for key,id_key in [('task_updates','task_id'),('package_updates','package_id'),('move_tasks','task_id'),('category_updates','source')]:unique([x[id_key] for x in delta[key]],key)
    unique(delta['remove_tasks'],'task removal')
    unique(delta['remove_packages'],'group removal')
    removed=set(delta['remove_tasks'])|{t.id for p in plan.packages if p.id in delta['remove_packages'] for t in p.tasks}
    touched={u['task_id'] for u in delta['task_updates']+delta['move_tasks']}
    if removed&touched or set(delta['remove_packages'])&{u['package_id'] for u in delta['package_updates']+delta['add_tasks']+delta['move_tasks']}:
        raise SemanticReferenceError('An edit cannot target a removed task or work group.')
    for u in delta['task_updates']:
        if u['task_id'] not in tasks:raise SemanticReferenceError('Unknown task correction target.')
        tasks[u['task_id']].update({k:v for k,v in u.items() if k!='task_id' and v is not None})
    renames={}
    old_titles={' '.join(q['title'].split()).casefold():pid for pid,q in groups.items()}
    for u in delta['package_updates']:
        if u['package_id'] not in groups:raise SemanticReferenceError('Unknown group correction target.')
        q=groups[u['package_id']]
        if u['title'] is not None:
            target_key=' '.join(u['title'].split()).casefold()
            if target_key in old_titles and old_titles[target_key]!=u['package_id']:
                raise SemanticReferenceError('A rename cannot reuse another existing work-group title; its prerequisite meaning would be ambiguous.')
            renames[' '.join(q['title'].split()).casefold()]=u['title']
        q.update({k:v for k,v in u.items() if k not in {'package_id','options'} and v is not None})
        if u['options'] is not None:q.update(u['options'])
    for u in delta['move_tasks']:
        if u['task_id'] not in tasks or u['package_id'] not in groups:raise SemanticReferenceError('Unknown task move target.')
        src=next(q for q in groups.values() if u['task_id'] in task_ids[id(q)])
        i=task_ids[id(src)].index(u['task_id'])
        task=src['tasks'].pop(i)
        task_ids[id(src)].pop(i)
        target=groups[u['package_id']]
        target['tasks'].append(task)
        task_ids[id(target)].append(u['task_id'])
    for tid in delta['remove_tasks']:
        if tid not in tasks:raise SemanticReferenceError('Unknown task removal target.')
        q=next(q for q in groups.values() if tid in task_ids[id(q)])
        i=task_ids[id(q)].index(tid)
        q['tasks'].pop(i)
        task_ids[id(q)].pop(i)
    for pid in delta['remove_packages']:
        if pid not in groups:raise SemanticReferenceError('Unknown group removal target.')
        groups.pop(pid)
    used=set(tasks)|{p.id for p in plan.packages}
    def fresh(prefix):
        i=1
        while f'{prefix}{i:03d}' in used:i+=1
        value=f'{prefix}{i:03d}'
        used.add(value)
        return value
    for u in delta['add_tasks']:
        if u['package_id'] not in groups:raise SemanticReferenceError('Unknown group for new task.')
        q=groups[u['package_id']]
        q['tasks'].append(u['task'])
        task_ids[id(q)].append(fresh('task-added-'))
    for q in delta['add_packages']:
        groups[fresh('pkg-')]=q
        task_ids[id(q)]=[fresh('task-added-') for _ in q['tasks']]
    for q in groups.values():
        for e in q['prerequisites']:
            key=' '.join(e['work_group'].split()).casefold()
            if key in renames:e['work_group']=renames[key]
    raw['packages']=list(groups.values())
    if not raw['packages'] or any(not q['tasks'] for q in raw['packages']):raise SemanticReferenceError('Review cannot leave an empty catalog or work group.')
    for u in delta['category_updates']:
        key=str(u['source'])
        if key not in raw['source_categories']:raise SemanticReferenceError('Category correction must select an existing source block.')
        raw['source_categories'][key]=u['category']
    for page,value in delta['visual_reviews'].items():
        if value is not None:raw['visual_reviews'][page]=value
        elif page not in raw['visual_reviews']:raise SemanticReferenceError('Cannot confirm a missing visual assessment.')
    for key in ('issues','assumptions'):
        if delta[key] is not None:raw[key]=delta[key]
    raw['summary']=delta['summary']
    identities=[{'id':pid,'tasks':task_ids[id(q)]} for pid,q in groups.items()]
    patch=convert(raw,source,plan,identities=identities)
    return record_wording_reviews(delta['wording_reviews'],questions,source,plan,patch,base)


def record_wording_reviews(delta,questions,source,plan,patch,base):
    """Evidence choices and fingerprints are checked/bound by code, not the model."""
    from .planning import apply_patch,resolve
    from .models import SourceInterpretation,SourceRange,Revision,Member
    from .source_interpretation import fingerprint
    updated=apply_patch(plan,patch)
    if base is None:base=Revision(members=[Member(id='review',name='Review',target=100,color='#000000')],requirements=[])
    rev,compilation_errors=resolve(updated,source,base,assign=False)
    from .source_review import source_checks
    compilation_errors += [i.message for i in source_checks(rev,source) if i.id.startswith(('local-continuation-','local-uncited-'))]
    def fail(message):
        # Report structural defects from the same proposed edit alongside wording
        # errors, so the one repair attempt can address the complete response.
        raise SemanticReferenceError('; '.join(dict.fromkeys([message]+compilation_errors)))
    signature=fingerprint(rev)
    lookup={p.id:p for p in source.passages}
    selectors,blocks=registry(source)
    expanded={u['id']:u['passage_ids'] for u in blocks}
    records=[]
    expected={f'q{i}' for i in range(len(questions))}
    if set(delta)!=expected:fail('Review every supplied wording question exactly once.')
    for index,q in enumerate(questions):
        assessment=delta[f'q{index}']
        ids=[]
        for choice in assessment['evidence']:
            if type(choice) is not int or not 0<=choice<len(selectors):fail('Unknown wording evidence selector.')
            selected=selectors[choice]
            ids.extend(expanded.get(selected,[selected]))
        if not assessment['reason'].strip():fail('Explain the wording decision.')
        if not ids or not set(ids)<=set(q['context_ids']) or not set(ids)&set(q['passage_ids']):fail('Wording assessment must cite its supplied source context.')
        required_ids=[selectors[i] for i in assessment['requirement_sources'] if type(i) is int and 0<=i<len(selectors)]
        if len(required_ids)!=len(assessment['requirement_sources']) or not set(required_ids)<=set(q['passage_ids']):fail('Requirement evidence must select the questioned source, not neighboring context.')
        if assessment['outcome'] in ('covered','missing') and not required_ids:fail('Identify the source passages that actually request the work.')
        if assessment['outcome']=='not_requirement' and required_ids:fail('Not-a-requirement must not declare operative requirement passages.')
        if assessment['outcome']=='covered':
            eligible=[t for r in rev.requirements if r.category=='assignable' and r.selected and (q['kind']!='submission' or r.scope=='required') for t in r.tasks]
            cited={r.passage_id for t in eligible for c in t.criteria for r in c.refs}
            if not set(required_ids)<=cited:fail('Covered wording requires source-linked acceptance criteria for the operative requirement passages; correct the plan or return uncertain/missing.')
        records.append(SourceInterpretation(finding_id=q['id'],source_sha256=source.sha256,plan_fingerprint=signature,
            outcome=assessment['outcome'],reason=assessment['reason'],requirement_refs=[SourceRange(passage_id=pid,start=0,end=len(lookup[pid].text)) for pid in dict.fromkeys(required_ids)],evidence=[SourceRange(passage_id=pid,start=0,end=len(lookup[pid].text)) for pid in dict.fromkeys(ids)]))
    # Keep only decisions still applicable to unchanged content; stale records are
    # never refreshed just because another finding was reviewed.
    keep=[r for r in plan.source_interpretations if r.plan_fingerprint==signature and r.source_sha256==source.sha256 and r.finding_id not in {a.finding_id for a in records}]
    patch.source_interpretations=keep+records
    return patch
