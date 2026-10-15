import copy
import pytest
from backend.models import Source,Revision,SourceInterpretation,issue_blocks
from backend.source_interpretation import questions,fingerprint,logical_units
from backend.source_review import source_checks
from backend.planning import resolve,apply_patch
from backend.semantic_plan import schema_for,convert,registry
from backend.semantic_review import review_schema,apply_review,snapshot
from tests.test_semantic_plan import response_for
from tests.test_semantic_review import empty_review,update_task
from tests.fixtures import manual_revision


def setup(source):
    plan=convert(schema_for(source).model_validate(response_for(source)),source)
    base=manual_revision(source)
    rev,_=resolve(plan,source,base,assign=False)
    qs=questions(rev,source)
    assert qs
    schema=review_schema(source,plan,questions=qs)
    return plan,base,qs,schema


def answer(source,qs,schema,outcome):
    ids,_=registry(source)
    raw=empty_review(schema)
    raw['wording_reviews']={f'q{i}':dict(outcome=outcome,reason='Specific source interpretation checked in full paragraph context.',evidence=[ids.index(q['passage_ids'][0])],requirement_sources=[ids.index(pid) for pid in q['passage_ids']] if outcome in ('covered','missing') else []) for i,q in enumerate(qs)}
    return raw


@pytest.mark.parametrize('outcome',['not_requirement','uncertain','missing'])
def test_evidence_bound_decisions_and_staleness(source,outcome):
    plan,base,qs,schema=setup(source)
    raw=answer(source,qs,schema,outcome)
    updated=apply_patch(plan,apply_review(schema.model_validate(raw),source,plan,qs,base))
    rev,_=resolve(updated,source,base,assign=False)
    findings=source_checks(rev,source)
    assert bool(findings)==(outcome!='not_requirement')
    assert any(issue_blocks(i) for i in findings)==(outcome=='missing')
    record=rev.source_interpretations[0]
    assert record.source_sha256==source.sha256 and record.plan_fingerprint==fingerprint(rev)
    # Owner changes keep source meaning; task edits invalidate the decision.
    rev.requirements[0].owner='another-owner'
    assert fingerprint(rev)==record.plan_fingerprint
    rev.requirements[0].tasks[0].criteria[0].text+=' Changed scope.'
    assert fingerprint(rev)!=record.plan_fingerprint
    assert source_checks(rev,source) and all(not issue_blocks(i) for i in source_checks(rev,source))


@pytest.mark.parametrize('defect',['no_decision','extra_decision','bad_source','context_only','blank_reason','false_covered','empty_required','requirement_context'])
def test_bad_review_cannot_waive_missing_work(source,defect):
    plan,base,qs,schema=setup(source)
    before=plan.model_dump_json()
    raw=answer(source,qs,schema,'not_requirement')
    if defect=='no_decision':raw['wording_reviews']={}
    if defect=='extra_decision':raw['wording_reviews']['invented']=copy.deepcopy(raw['wording_reviews']['q0'])
    if defect=='bad_source':raw['wording_reviews']['q0']['evidence']=[99999]
    if defect=='context_only':
        ids,_=registry(source)
        pid=next(p for p in qs[0]['context_ids'] if p not in qs[0]['passage_ids'])
        raw['wording_reviews']['q0']['evidence']=[ids.index(pid)]
    if defect=='empty_required':raw['wording_reviews']['q0']['outcome']='covered'
    if defect=='requirement_context':
        ids,_=registry(source)
        pid=next(p for p in qs[0]['context_ids'] if p not in qs[0]['passage_ids'])
        raw['wording_reviews']['q0'].update(outcome='covered',requirement_sources=[ids.index(pid)])
    if defect=='blank_reason':raw['wording_reviews']['q0']['reason']=' '
    if defect=='false_covered':
        raw['wording_reviews']['q0']['outcome']='covered'
        raw['wording_reviews']['q0']['requirement_sources']=[registry(source)[0].index(pid) for pid in qs[0]['passage_ids']]
    with pytest.raises(ValueError):apply_review(schema.model_validate(raw),source,plan,qs,base)
    assert plan.model_dump_json()==before


def test_repair_and_covered_verdict_are_applied_together(source):
    plan,base,qs,schema=setup(source)
    raw=answer(source,qs,schema,'covered')
    ids,_=registry(source)
    task=plan.packages[0].tasks[0]
    criteria=snapshot(plan,source)['packages'][0]['tasks'][0]['criteria']
    criteria += [dict(text='Package the required submission.',sources=[ids.index(pid) for pid in q['passage_ids']]) for q in qs]
    raw['task_updates']=[update_task(schema,task.id,criteria=criteria)]
    result=apply_patch(plan,apply_review(schema.model_validate(raw),source,plan,qs,base))
    rev,_=resolve(result,source,base,assign=False)
    assert not source_checks(rev,source)
    assert result.packages[0].tasks[0].scores==task.scores
    assert result.source_interpretations[0].outcome=='covered'


def test_confirmed_missing_survives_reclassification_in_same_response(source):
    plan,base,qs,schema=setup(source)
    raw=answer(source,qs,schema,'missing')
    # Even if a wording signal disappears after an edit, an explicit missing
    # verdict cannot be discarded. Required evidence checks remain separate.
    task=plan.packages[0].tasks[0]
    ids,_=registry(source)
    criteria=snapshot(plan,source)['packages'][0]['tasks'][0]['criteria']+[dict(text='Submit required PDF.',sources=[ids.index(p) for p in qs[0]['passage_ids']])]
    raw['task_updates']=[update_task(schema,task.id,criteria=criteria)]
    result=apply_patch(plan,apply_review(schema.model_validate(raw),source,plan,qs,base))
    rev,_=resolve(result,source,base,assign=False)
    assert any(issue_blocks(i) and 'Confirmed missing' in i.message for i in source_checks(rev,source))


def test_logical_grouping_keeps_wrapped_list_items_and_table_context():
    import pymupdf
    from backend.pdf import extract
    doc=pymupdf.open()
    p=doc.new_page()
    p.insert_text((40,60),'1. Include the results\nand explain the differences.\n2. Submit one PDF.',fontsize=10)
    p.insert_text((40,130),'I\ninclude\nthis for context only.',fontsize=10)
    p.insert_text((40,210),'Method')
    p.insert_text((260,210),'Output')
    p.insert_text((40,240),'Example')
    p.insert_text((260,240),'Report')
    source=extract(doc.tobytes())
    before=source.model_dump_json()
    units=logical_units(source)
    assert any(u['text']=='1. Include the results and explain the differences.' for u in units)
    assert any(u['text']=='2. Submit one PDF.' for u in units)
    assert any(u['text']=='I include this for context only.' for u in units)
    row=next(u for u in units if 'Report' in u['text'])
    lookup={p.id:p.text for p in source.passages}
    assert 'Example' in [lookup[pid] for pid in row['context']]
    assert source.model_dump_json()==before


def test_confirmed_missing_uses_existing_bounded_repair(tmp_path,data,source):
    from fastapi.testclient import TestClient
    from backend.app import create_app
    from tests.fixtures import FixtureProvider
    from tests.test_drafts import upload,start,wait
    class Reviewer(FixtureProvider):
        semantic_plan_protocol=True
        source_ledger_protocol=True
        def parse(self,schema,instruction,data):
            self.calls.append(schema.__name__)
            if schema.__name__=='SemanticPlan':
                raw=response_for(source)
                raw['visual_reviews']={str(n):dict(observation='Fixture inspected',needs_review=False,finding_assessments={f['id']:dict(outcome='clear',observation='Readable') for f in data['layout_findings'] if f['page']==n}) for n in data.get('visual_review_pages',[])}
                return schema.model_validate(raw)
            assert data['wording_questions']
            delta=empty_review(schema)
            for q in data['wording_questions']:
                delta['wording_reviews'][q['question']]=dict(outcome='missing' if len(self.calls)==2 else 'covered',reason='The shared PDF submission needs an explicit criterion in required work.',evidence=q['sources'],requirement_sources=q['sources'])
            if len(self.calls)==3:
                task=data['current_plan']['packages'][0]['tasks'][0]
                criteria=task['criteria']+[dict(text='Submit the PDF with citations.',sources=q['sources']) for q in data['wording_questions']]
                delta['task_updates']=[update_task(schema,task['id'],criteria=criteria)]
            return schema.model_validate(delta)
    provider=Reviewer()
    with TestClient(create_app(tmp_path,lambda:provider,auth_required=False)) as client:
        _,url=upload(client,data)
        start(client,url)
        result=wait(client,url)
        assert provider.calls==['SemanticPlan','SemanticReview','SemanticReview']
        assert result['jobs'][0]['status']=='completed',result['jobs'][0]
        assert not result['validation'] and not result['source_checks']
        assert not result['revision']['review_decisions']
        assert result['revision']['source_interpretations'][0]['outcome']=='covered'


def test_ai_decisions_are_server_owned_on_manual_edits(source):
    from backend.planning_validation import normalize_edit
    plan,base,qs,schema=setup(source)
    raw=answer(source,qs,schema,'uncertain')
    result=apply_patch(plan,apply_review(schema.model_validate(raw),source,plan,qs,base))
    old,_=resolve(result,source,base,assign=False)
    new=old.model_copy(deep=True)
    new.source_interpretations[0].outcome='not_requirement'
    checked=normalize_edit(old,new)
    assert checked.source_interpretations==old.source_interpretations


def test_optional_aside_does_not_hide_a_required_instruction():
    import pymupdf
    from backend.pdf import extract
    from backend.models import SourceClassification,SourceRange
    from tests.fixtures import members
    doc=pymupdf.open()
    p=doc.new_page()
    p.insert_text((40,60),'Include the main results.\nAn optional appendix may contain additional plots.',fontsize=10)
    source=extract(doc.tobytes())
    rev=Revision(format_version=3,members=members(),requirements=[],classifications=[SourceClassification(id=p.id,category='context',refs=[SourceRange(passage_id=p.id,start=0,end=len(p.text))],summary=p.text) for p in source.passages])
    qs=questions(rev,source)
    assert len(qs)==1 and len(qs[0]['passage_ids'])==2


def test_covered_instruction_does_not_require_criteria_for_explanatory_context(source):
    plan,base,qs,_=setup(source)
    ids,_=registry(source)
    q=copy.deepcopy(qs[0])
    explanatory=next(pid for pid in q['context_ids'] if pid not in q['passage_ids'])
    operative=list(q['passage_ids'])
    q['passage_ids'].append(explanatory)
    qs=[q]
    schema=review_schema(source,plan,questions=qs)
    raw=answer(source,qs,schema,'covered')
    raw['wording_reviews']['q0']['requirement_sources']=[ids.index(pid) for pid in operative]
    task=plan.packages[0].tasks[0]
    criteria=snapshot(plan,source)['packages'][0]['tasks'][0]['criteria']
    criteria.append(dict(text='Complete the requested submission.',sources=[ids.index(pid) for pid in operative]))
    raw['task_updates']=[update_task(schema,task.id,criteria=criteria)]
    updated=apply_patch(plan,apply_review(schema.model_validate(raw),source,plan,qs,base))
    assert [r.passage_id for r in updated.source_interpretations[0].requirement_refs]==operative
    assert all(explanatory not in c.passage_ids for c in updated.packages[0].tasks[0].criteria)


def test_invalid_wording_reports_structural_errors_in_the_same_repair(source):
    plan,base,qs,schema=setup(source)
    raw=answer(source,qs,schema,'covered')
    # No criterion added, plus an independent erroneous required classification.
    selectors,blocks=registry(source)
    overview=next(c for c in plan.classifications if c.category=='context')
    unit=next(u for u in blocks if u['passage_ids']==overview.passage_ids)
    raw['category_updates']=[dict(source=selectors.index(unit['id']),category='required')]
    with pytest.raises(ValueError) as exc:apply_review(schema.model_validate(raw),source,plan,qs,base)
    assert 'Covered wording requires' in str(exc.value)
    assert 'no accountable task' in str(exc.value)
