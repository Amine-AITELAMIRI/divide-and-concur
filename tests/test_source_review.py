from copy import deepcopy
import pymupdf as fitz
from backend.pdf import extract
from backend.models import (Revision, Requirement, PlannedTask, Deliverable,
    SourceRange, SourceClassification, Dependency, ComputeDemand)
from backend.source_review import source_checks
from backend.validation import validate
from .fixtures import members
from .planning_fixtures import scores


def example():
    doc=fitz.open()
    page=doc.new_page()
    page.insert_text((40,70),'Sweep max_depth over {2, 4, 6, 8, 10,\n12, 15, 20, None} and report:',fontsize=10)
    page.insert_text((40,130),'A one-paragraph statement of who did what (teams).',fontsize=10)
    page.insert_text((40,170),'Use Fashion-MNIST for classification and California Housing for regression.',fontsize=10)
    source=extract(doc.tobytes())
    ps=source.passages
    ref=lambda p:SourceRange(passage_id=p.id,start=0,end=len(p.text))
    t=PlannedTask(id='t',title='Experiments',origin='stated',necessity='Required',refs=[ref(ps[0])],criteria=[Deliverable(text='Run the depth sweep.',refs=[ref(ps[0])])],scores=scores(),compute=ComputeDemand())
    q=Requirement(id='work',title='Experiments',description='Experiment work',category='assignable',owner='m1',refs=t.refs,tasks=[t],effort=3)
    cs=[SourceClassification(id='c'+str(i),category='required' if i<2 else 'context',refs=[ref(p)],task_ids=['t'] if i<2 else [],summary=p.text) for i,p in enumerate(ps)]
    cs[0].refs += cs.pop(1).refs
    rev=Revision(format_version=3,members=members(),requirements=[q],classifications=cs,extraction_acknowledged=True)
    return source,rev


def test_structural_coverage_does_not_certify_submission_or_wrapped_evidence():
    source,rev=example()
    assert not validate(rev,source,final=True,require_review=False)
    findings=source_checks(rev,source)
    assert any('submission' in i.id for i in findings)
    assert any('continuation' in i.id and '12, 15' in i.message for i in findings)
    assert any('required source' in e for e in validate(rev,source,final=True))
    assert all(i.allocation_impact=='advisory' for i in findings if 'submission' in i.id)
    # Correct classifications AND actual criteria/evidence, not a magic acknowledgment.
    q=rev.requirements[0]
    t=q.tasks[0]
    for c in rev.classifications[:3]:
        c.category='required'
        c.task_ids=['t']
        for ref in c.refs:
            if ref not in t.refs:t.refs.append(ref)
            if ref not in q.refs:q.refs.append(ref)
            t.criteria.append(Deliverable(text=next(p.text for p in source.passages if p.id==ref.passage_id),refs=[ref]))
    assert not source_checks(rev,source)


def test_dataset_contradiction_checks_source_and_does_not_rewrite():
    source,rev=example()
    t=rev.requirements[0].tasks[0]
    t.criteria[0].text='Train HistGradientBoostingClassifier and GradientBoostingRegressor on California Housing.'
    original=rev.model_dump()
    assert any('dataset' in i.id for i in source_checks(rev,source))
    assert rev.model_dump()==original
    t.criteria[0].text='Train HistGradientBoostingClassifier on Fashion-MNIST and GradientBoostingRegressor on California Housing.'
    assert not any('dataset' in i.id for i in source_checks(rev,source))


def test_optional_reuse_does_not_create_blocking_cycle(source):
    from .test_planning import scored
    rev=scored(source)
    edge=rev.dependencies[0]
    rev.dependencies.append(Dependency(source=edge.target,target=edge.source,kind='inferred',blocking=False,explanation='Optional reuse, not required sequencing',artifact='Compatible results'))
    assert not validate(rev,source,final=True,require_review=False)
    rev.dependencies[-1].blocking=True
    assert any('cycle' in e for e in validate(rev,source))

def test_noun_phrase_submission_checklist_is_not_silently_context():
    from tests.planning_fixtures import scores
    from backend.models import Member
    doc=fitz.open()
    page=doc.new_page()
    page.insert_text((40,60),'Deliverables',fontsize=14)
    page.insert_text((40,90),'Results tables as CSV',fontsize=10)
    page.insert_text((40,120),'Bonus',fontsize=14)
    page.insert_text((40,150),'Optional demonstration video',fontsize=10)
    source=extract(doc.tobytes())
    ref=lambda p:SourceRange(passage_id=p.id,start=0,end=len(p.text))
    r=Revision(format_version=3,members=members(),requirements=[],classifications=[SourceClassification(id=p.id,category='context',refs=[ref(p)],summary=p.text) for p in source.passages])
    result=source_checks(r,source)
    assert len(result)==1 and 'CSV' in result[0].message
    key=result[0].id.removeprefix('local-obligation-')
    r.review_decisions[key]='This reference describes the already owned summary output; the criteria are checked by the organizer.'
    assert source_checks(r,source)==[]


def test_clipped_code_review_bound_to_source_and_revision():
    from backend.layout import source_layout,layout_review_errors,review_key
    doc=fitz.open()
    page=doc.new_page()
    page.insert_text((40,60),'Tool mapping')
    page.insert_text((40,100),'Python')
    page.insert_text((300,100),'fit_example(')
    source=extract(doc.tobytes())
    r=Revision(members=members(),requirements=[])
    layout=source_layout(source)
    finding=next(f for f in layout['findings'] if f['kind']=='code_boundary')
    assert layout_review_errors(r,source)
    r.review_decisions[review_key(source,finding)]='Original table is clipped. Use the intact alternative; no command was reconstructed.'
    assert layout_review_errors(r,source)==[]
    assert source_layout(source)==layout


def test_standalone_bullet_is_not_a_missing_requirement():
    source,rev=example()
    # Same source block as cited instruction; a list marker itself is not work.
    p=source.passages[1]
    p.text='• '
    p.analysis_text=p.text
    findings=source_checks(rev,source)
    assert not any(i.id=='local-continuation-'+p.id for i in findings)
    # A meaningful continuation is still flagged.
    p.text='12, 15, 20, None} and report:'
    assert any(i.id=='local-continuation-'+p.id for i in source_checks(rev,source))


def submission_example():
    doc=fitz.open()
    page=doc.new_page()
    page.insert_text((40,70),'Submit your code as a notebook that runs without modification.',fontsize=10)
    source=extract(doc.tobytes())
    p=source.passages[0]
    ref=SourceRange(passage_id=p.id,start=0,end=len(p.text))
    task=PlannedTask(id='submission',title='Package submission',origin='stated',necessity='Required',refs=[ref],criteria=[Deliverable(text=p.text,refs=[ref])],scores=scores(),compute=ComputeDemand())
    rev=Revision(format_version=3,members=members(),requirements=[Requirement(id='package',category='assignable',owner='m1',refs=[ref],tasks=[task])],classifications=[SourceClassification(id='shared-rule',category='shared',refs=[ref],summary=p.text)])
    return source,rev


def test_shared_submission_rule_with_required_criterion_is_covered():
    source,rev=submission_example()
    before=rev.model_dump()
    assert source_checks(rev,source)==[]
    assert rev.model_dump()==before
    # Shared visibility alone cannot replace actual delivery work.
    rev.requirements[0].tasks[0].criteria=[]
    assert any('submission' in i.id for i in source_checks(rev,source))


def test_optional_submission_does_not_cover_mandatory_delivery():
    source,rev=submission_example()
    rev.requirements[0].scope='optional'
    assert any('submission' in i.id for i in source_checks(rev,source))
    rev.requirements[0].scope='required'
    rev.requirements[0].selected=False
    assert any('submission' in i.id for i in source_checks(rev,source))


def test_fragmented_explanatory_verb_is_not_a_command():
    doc=fitz.open()
    page=doc.new_page()
    page.insert_text((40,70),'I\ninclude\nthis just for general knowledge.',fontsize=10)
    page.insert_text((40,160),'include\nyour results in the report.',fontsize=10)
    source=extract(doc.tobytes())
    rev=Revision(format_version=3,members=members(),requirements=[],classifications=[SourceClassification(id=p.id,category='context',refs=[SourceRange(passage_id=p.id,start=0,end=len(p.text))],summary=p.text) for p in source.passages])
    findings=source_checks(rev,source)
    assert len(findings)==1
    assert findings[0].refs[0].passage_id==source.passages[3].id


def test_wrapped_polite_instruction_still_needs_coverage():
    doc=fitz.open()
    page=doc.new_page()
    page.insert_text((40,70),'Please\ninclude\nyour results in the report.',fontsize=10)
    source=extract(doc.tobytes())
    rev=Revision(format_version=3,members=members(),requirements=[],classifications=[SourceClassification(id=p.id,category='context',refs=[SourceRange(passage_id=p.id,start=0,end=len(p.text))],summary=p.text) for p in source.passages])
    findings=source_checks(rev,source)
    assert len(findings)==1
    assert [r.passage_id for r in findings[0].refs]==[p.id for p in source.passages]
