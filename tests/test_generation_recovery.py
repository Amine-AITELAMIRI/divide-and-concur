"""Regression coverage for automatic recovery; no fixture-specific correction path."""
import json
import pytest
from fastapi.testclient import TestClient
from backend.app import create_app
from backend.planning import Plan,PlanPatch,CoverageRepair,CoverageAddition,payload,resolve
from backend.models import Source,Revision
from backend.source_context import reading_units,context_refs
from tests.fixtures import FixtureProvider,manual_revision
from tests.planning_fixtures import plan,patch
from tests.test_drafts import upload,start,wait


def test_generation_repairs_verification_coverage_once_without_edit(tmp_path,data):
    class Repair(FixtureProvider):
        def parse(self,schema,instruction,data):
            if schema is PlanPatch:
                self.calls.append('PlanPatch')
                p=Plan.model_validate(data['plan'])
                self.removed=p.classifications.pop()
                return patch(p).model_copy(update={'remove_classification_ids':[self.removed.id]})
            if schema is CoverageRepair:
                self.calls.append('CoverageRepair')
                # A missing context fragment belongs to the remaining context group.
                cid=next(c['id'] for c in data['classifications'] if c['category']=='context')
                return CoverageRepair(additions=[CoverageAddition(classification_id=cid,passage_ids=data['missing_passage_ids'])],summary='Restored context')
            return super().parse(schema,instruction,data)
    provider=Repair()
    with TestClient(create_app(tmp_path,lambda:provider,auth_required=False)) as c:
        _,url=upload(c,data)
        start(c,url)
        p=wait(c,url)
        assert p['current_revision']==2,p['jobs'][0]
        assert provider.calls==['Plan','PlanPatch','CoverageRepair']
        assert json.loads(p['jobs'][0]['details'])['automatic_repair_attempted']
        assert all(i['allocation_impact']=='advisory' for i in p['source_checks']) and p['approved_revision'] is None


def test_unresolved_repair_is_bounded_and_does_not_apply(tmp_path,data):
    class Bad(FixtureProvider):
        def parse(self,schema,instruction,data):
            if schema is PlanPatch:
                self.calls.append('PlanPatch')
                p=Plan.model_validate(data['plan'])
                q=p.packages[0].model_copy(deep=True)
                q.tasks[0].passage_ids=['not-a-source-id']
                return patch(p).model_copy(update={'upsert_packages':[q]})
            return super().parse(schema,instruction,data)
    provider=Bad()
    with TestClient(create_app(tmp_path,lambda:provider,auth_required=False)) as c:
        _,url=upload(c,data)
        start(c,url)
        p=wait(c,url)
        assert p['current_revision']==1 and p['jobs'][0]['status']=='failed'
        assert provider.calls==['Plan','PlanPatch','PlanPatch']
        d=json.loads(p['jobs'][0]['details'])
        assert d['checkpoint_id'] and d['validation_errors']


def test_helpful_reuse_survives_resolution_without_false_cycle(source):
    p=plan(payload(source))
    d=p.dependencies[0]
    p.dependencies.append(d.model_copy(update={'source':d.target,'target':d.source,'blocking':False}))
    r,errors=resolve(p,source,manual_revision(source))
    assert not errors
    assert any(not d.blocking for d in r.dependencies)


def test_wrapped_source_is_attached_as_context_without_new_work():
    import pymupdf
    from backend.pdf import extract
    from backend.models import SourceRange
    doc=pymupdf.open()
    pg=doc.new_page()
    pg.insert_text((40,50),'Implement the requested comparison\nusing the following settings.',fontsize=11)
    source=extract(doc.tobytes())
    a,b=source.passages
    own=[SourceRange(passage_id=a.id,start=0,end=len(a.text))]
    assert [r.passage_id for r in context_refs(source,own)]==[b.id]
    units,_=reading_units(source)
    assert units[0]['passage_ids']==[a.id,b.id]
    assert own[0].end==len(a.text)


def test_source_completeness_findings_are_sent_into_automatic_review(tmp_path,data):
    class Inspect(FixtureProvider):
        def parse(self,schema,instruction,data):
            if schema is Plan:
                p=super().parse(schema,instruction,data)
                # A criterion is detached from a required instruction but still structurally valid.
                self.original=p.model_copy(deep=True)
                p.packages[1].tasks[0].criteria[0].passage_ids=p.packages[0].tasks[0].passage_ids
                return p
            if schema is PlanPatch:
                self.calls.append('PlanPatch')
                assert any(q['kind']=='obligation' for q in data['wording_questions'])
                return patch(self.original).model_copy(update={'upsert_packages':[self.original.packages[1]]})
            return super().parse(schema,instruction,data)
    provider=Inspect()
    with TestClient(create_app(tmp_path,lambda:provider,auth_required=False)) as c:
        _,url=upload(c,data)
        start(c,url)
        p=wait(c,url)
        assert p['current_revision']==2,p['jobs'][0]
        assert all(i['allocation_impact']=='advisory' for i in p['source_checks'])


def test_polling_endpoint_is_small_and_project_scoped(tmp_path,data):
    with TestClient(create_app(tmp_path,FixtureProvider,auth_required=False)) as c:
        p,url=upload(c,data)
        jid=start(c,url)
        wait(c,url)
        response=c.get(url+'/jobs/'+jid)
        assert response.status_code==200
        assert response.json()['status']=='completed'
        assert 'source' not in response.json() and len(response.content)<20000
        assert c.get('/api/projects/not-this-project/jobs/'+jid).status_code==404


def test_background_learning_and_code_are_not_extra_deliverables():
    import pymupdf
    from backend.pdf import extract
    from backend.source_review import source_checks
    from backend.models import SourceRange,SourceClassification
    from tests.fixtures import members
    doc=pymupdf.open()
    pg=doc.new_page()
    for y,text in [(40,'1. Background'),(70,'The first goal must be undone before the next.'),(100,'2. Learning objectives'),(130,'1. Use the supplied tools to learn search.'),(160,'3. What you will build'),(190,'Implement the solver.')]:pg.insert_text((40,y),text,fontsize=10)
    source=extract(doc.tobytes())
    _,roles=reading_units(source)
    assert roles[source.passages[1].id]=='background'
    assert roles[source.passages[3].id]=='learning'
    assert roles[source.passages[-1].id]=='instructions'
    rev=Revision(format_version=3,members=members(),requirements=[],classifications=[SourceClassification(id=p.id,category='context',refs=[SourceRange(passage_id=p.id,start=0,end=len(p.text))],summary=p.text) for p in source.passages])
    findings=source_checks(rev,source)
    assert len(findings)==1 and 'Implement the solver' in findings[0].message


def test_invalid_patch_is_repaired_from_last_valid_checkpoint(tmp_path,data):
    class Conflict(FixtureProvider):
        def parse(self,schema,instruction,data):
            if schema is PlanPatch:
                self.calls.append('PlanPatch')
                p=Plan.model_validate(data['plan'])
                result=patch(p)
                if self.calls.count('PlanPatch')==1:
                    result.remove_package_ids=['invented-removal']
                else:
                    assert any('removal' in x for x in data['validation_errors'])
                return result
            return super().parse(schema,instruction,data)
    provider=Conflict()
    with TestClient(create_app(tmp_path,lambda:provider,auth_required=False)) as c:
        _,url=upload(c,data)
        start(c,url)
        p=wait(c,url)
        assert p['current_revision']==2,p['jobs'][0]
        assert provider.calls==['Plan','PlanPatch','PlanPatch']


def test_final_repair_timeout_retains_latest_checkpoint(tmp_path,data):
    import asyncio
    class SlowRepair(FixtureProvider):
        async def parse(self,schema,instruction,data):
            if schema is PlanPatch and self.calls.count('PlanPatch')==1:
                await asyncio.sleep(10)
            result=super().parse(schema,instruction,data)
            if schema is PlanPatch:result.remove_package_ids=['unknown']
            return result
    with TestClient(create_app(tmp_path,SlowRepair,auth_required=False,operation_timeout=.5)) as c:
        _,url=upload(c,data)
        start(c,url)
        p=wait(c,url)
        assert p['current_revision']==1 and p['jobs'][0]['status']=='failed'
        assert 'latest complete plan is saved' in p['jobs'][0]['error']
        assert json.loads(p['jobs'][0]['details'])['checkpoint_id']


def test_identical_classifications_normalize_but_conflicts_remain(source):
    from backend.planning import normalize_classifications
    p=plan(payload(source))
    duplicate=p.classifications[0].model_copy(deep=True)
    duplicate.id='duplicate'
    p.classifications.append(duplicate)
    before=p.model_dump()
    fixed=normalize_classifications(p)
    assert len(fixed.classifications)==len(p.classifications)-1
    assert p.model_dump()==before and fixed.packages==p.packages
    duplicate.category='shared'
    fixed=normalize_classifications(p)
    assert len(fixed.classifications)==len(p.classifications)
    assert any('overlap' in e for e in resolve(fixed,source,manual_revision(source))[1])


def test_block_selectors_expand_exactly_without_inventing_text(source):
    from backend.planning import expand_source_selectors
    p=plan(payload(source))
    units,_=reading_units(source)
    unit=next(u for u in units if u['kind']=='source_block')
    p.packages[0].tasks[0].passage_ids=[unit['id']]
    p.packages[0].tasks[0].criteria[0].passage_ids=[unit['id']]
    p.classifications[0].passage_ids=[unit['id']]
    fixed=expand_source_selectors(p,source)
    assert fixed.packages[0].tasks[0].passage_ids==unit['passage_ids']
    assert fixed.classifications[0].passage_ids==unit['passage_ids']
    assert fixed.packages[0].tasks[0].criteria[0].passage_ids==unit['passage_ids']
    assert p.packages[0].tasks[0].passage_ids==[unit['id']]
    p.packages[0].tasks[0].passage_ids=['unit:nonexistent']
    assert any('Unknown source' in e for e in resolve(p,source,manual_revision(source))[1])


def test_passage_unit_ids_match_the_accepted_selectors(source):
    data=payload(source)
    valid={u['id'] for u in data['reading_units'] if u['kind']=='source_block'}
    assert all(p['unit_id'] in valid for p in data['passages'])


def test_source_ledger_schema_requires_all_blocks_and_rejects_extras(source):
    import pytest
    from backend.source_ledger import schema_for,convert
    p=plan(payload(source))
    units,_=reading_units(source)
    units=[u for u in units if u['kind']=='source_block']
    by_passage={pid:c for c in p.classifications for pid in c.passage_ids}
    raw=p.model_dump()
    raw.pop('classifications')
    raw.pop('source_interpretations')
    raw['source_ledger']={u['id']:{'category':by_passage[u['passage_ids'][0]].category,'task_ids':by_passage[u['passage_ids'][0]].task_ids} for u in units}
    schema=schema_for(source)
    response=schema.model_validate(raw)
    result=convert(response,source)
    assert not resolve(result,source,manual_revision(source))[1]
    original=raw['source_ledger'].copy()
    raw['source_ledger'].pop(units[0]['id'])
    with pytest.raises(ValueError):schema.model_validate(raw)
    raw['source_ledger']=original
    raw['source_ledger']['unknown']={'category':'context','task_ids':[]}
    with pytest.raises(ValueError):schema.model_validate(raw)


@pytest.mark.parametrize('missing_handoff',[False,True])
def test_production_ledger_adapter_runs_full_generation_without_manual_edits(tmp_path,data,missing_handoff):
    class LedgerProvider(FixtureProvider):
        source_ledger_protocol=True
        def parse(self,schema,instruction,data):
            self.calls.append(schema.__name__)
            if schema.__name__=='DependencyRepair':
                return schema(dependencies=plan(data).dependencies,summary='Restored the required artifact handoff')
            p=plan(data)
            units=data['reading_units']
            by_passage={pid:c for c in p.classifications for pid in c.passage_ids}
            ledger={u['id']:{'category':by_passage[u['passage_ids'][0]].category,'task_ids':by_passage[u['passage_ids'][0]].task_ids} for u in units if u['kind']=='source_block'}
            fields={k:p.model_dump()[k] for k in ['dependencies','issues','assumptions','visual_reviews']}
            fields['source_ledger']=ledger
            fields['completion_reviews']=[{'package_id':q.id,'prerequisite_package_ids':[e.source for e in p.dependencies if e.target==q.id and e.blocking],'explanation':'Needs the specified artifact; otherwise uses original inputs.'} for q in p.packages]
            if schema.__name__=='SourceLedgerCatalog':fields['packages']=p.model_dump()['packages']
            else:
                fields.update(upsert_packages=[],remove_package_ids=[],summary='Checked all blocks')
                if missing_handoff:fields['dependencies']=[]
            return schema.model_validate(fields)
    provider=LedgerProvider()
    with TestClient(create_app(tmp_path,lambda:provider,auth_required=False)) as c:
        _,url=upload(c,data)
        start(c,url)
        p=wait(c,url)
        assert p['current_revision']==2,p['jobs'][0]
        assert provider.calls==['SourceLedgerCatalog','SourceLedgerReview']+(['DependencyRepair'] if missing_handoff else [])
        assert all(i['allocation_impact']=='advisory' for i in p['source_checks'])


def test_completion_audit_catches_missing_final_handoff_even_if_preparation_can_start(source):
    from backend.planning import CompletionReview
    from backend.source_ledger import completion_errors
    p=plan(payload(source))
    edge=p.dependencies[0]
    p.completion_reviews=[CompletionReview(package_id=q.id,prerequisite_package_ids=[edge.source] if q.id==edge.target else [],explanation='Prepare early, but actual results are needed to finish.' if q.id==edge.target else 'Uses the original inputs.') for q in p.packages]
    assert not completion_errors(p)
    p.dependencies[0].blocking=False
    assert any('blocking artifact dependency is missing' in e for e in completion_errors(p))
    p.dependencies[0].blocking=True
    p.completion_reviews.pop()
    assert any('missing independent completion-input review' in e for e in completion_errors(p))


def test_completion_audit_rejects_unknown_and_duplicate_packages(source):
    from backend.planning import CompletionReview
    from backend.source_ledger import completion_errors
    p=plan(payload(source))
    q=p.packages[0].id
    item=CompletionReview(package_id=q,prerequisite_package_ids=['unknown',q],explanation='Invalid references')
    p.completion_reviews=[item,item]
    errors=completion_errors(p)
    assert any('each known package once' in e for e in errors)
    assert any('different known package' in e for e in errors)


def test_criterion_citations_count_as_accountable_task_evidence(source):
    p=plan(payload(source))
    task=p.packages[0].tasks[0]
    evidence=task.passage_ids[0]
    task.passage_ids=p.packages[1].tasks[0].passage_ids.copy()
    assert evidence in task.criteria[0].passage_ids
    rev,errors=resolve(p,source,manual_revision(source),assign=False)
    assert not any('must cite its classified source' in error for error in errors)
    # A different task's citation cannot satisfy this task's obligation.
    task.criteria[0].passage_ids=task.passage_ids.copy()
    assert any('must cite its classified source' in e for e in resolve(p,source,manual_revision(source),assign=False)[1])


def test_colliding_patch_rejected_without_mutating_catalog(source):
    import pytest
    from backend.planning import apply_patch
    p=plan(payload(source))
    before=p.model_dump()
    broken=p.packages[0].model_copy(deep=True)
    broken.tasks.append(p.packages[1].tasks[0].model_copy(update={'id':p.packages[1].id}))
    with pytest.raises(ValueError,match='Patch rejected'):
        apply_patch(p,patch(p).model_copy(update={'upsert_packages':[broken]}))
    assert p.model_dump()==before


def test_completion_collision_does_not_invent_missing_handoffs(source):
    from backend.planning import CompletionReview
    from backend.source_ledger import completion_errors
    p=plan(payload(source))
    edge=p.dependencies[0]
    for pkg in p.packages:
        pkg_tasks=[edge.source] if pkg.id==edge.target else []
        p.completion_reviews.append(CompletionReview(package_id=pkg.id,prerequisite_package_ids=pkg_tasks,explanation='Source inputs'))
    p.packages[0].tasks.append(p.packages[1].tasks[0].model_copy(update={'id':edge.target}))
    errors=completion_errors(p)
    assert any('ambiguous' in e for e in errors)
    assert not any('blocking artifact dependency is missing' in e for e in errors)


def test_unconfirmed_dataset_wording_is_advisory_and_cannot_restructure(tmp_path,data):
    import pymupdf as fitz
    from backend.planning import CriteriaRepair,TaskCriteriaText
    pdf=fitz.open(stream=data,filetype='pdf')
    page=pdf.new_page()
    page.insert_text((40,60),'Use Fashion-MNIST for classification and California Housing for regression.',fontsize=10)
    data=pdf.tobytes()
    pdf.close()
    class Wording(FixtureProvider):
        def parse(self,schema,instruction,data):
            if schema is Plan:
                result=super().parse(schema,instruction,data)
                result.packages[0].tasks[0].criteria[0].text='Train HistGradientBoostingClassifier and GradientBoostingRegressor on California Housing.'
                for classification in result.classifications:
                    if classification.summary.startswith('Use Fashion-MNIST'):classification.category='shared'
                self.original=result.model_copy(deep=True)
                return result
            if schema is CriteriaRepair:
                self.calls.append('CriteriaRepair')
                assert len(data['affected_tasks'])==1
                t=data['affected_tasks'][0]
                return CriteriaRepair(tasks=[TaskCriteriaText(task_id=t['id'],texts=['Train HistGradientBoostingClassifier on Fashion-MNIST and GradientBoostingRegressor on California Housing.'])],summary='Explicit datasets')
            return super().parse(schema,instruction,data)
    provider=Wording()
    with TestClient(create_app(tmp_path,lambda:provider,auth_required=False)) as c:
        _,url=upload(c,data)
        start(c,url)
        p=wait(c,url)
        assert p['jobs'][0]['status']=='completed',p['jobs'][0]
        assert provider.calls==['Plan','PlanPatch']
        assert any(i['id'].startswith('local-dataset-') for i in p['source_checks'])
        assert all(i['allocation_impact']=='advisory' for i in p['source_checks'])
        tasks=[t for r in p['revision']['requirements'] for t in r['tasks']]
        assert [t['id'] for t in tasks]==[t.id for pkg in provider.original.packages for t in pkg.tasks]
        assert tasks[0]['scores']==provider.original.packages[0].tasks[0].scores.model_dump()


def test_criteria_repair_rejects_unknown_tasks_and_changed_criterion_counts(source):
    import pytest
    from backend.planning import CriteriaRepair,TaskCriteriaText,apply_criteria_repair
    p=plan(payload(source))
    task=p.packages[0].tasks[0]
    before=p.model_dump()
    for tid,texts in [('unknown',['Text']), (task.id,['One','Two'])]:
        repair=CriteriaRepair(tasks=[TaskCriteriaText(task_id=tid,texts=texts)],summary='Invalid')
        with pytest.raises(ValueError):apply_criteria_repair(p,repair,[task.id])
        assert p.model_dump()==before


def test_malformed_final_repair_keeps_prior_checkpoint(tmp_path,data):
    class Collision(FixtureProvider):
        def parse(self,schema,instruction,data):
            if schema is PlanPatch:
                self.calls.append('PlanPatch')
                p=Plan.model_validate(data['plan'])
                package=p.packages[0].model_copy(deep=True)
                package.tasks.append(p.packages[1].tasks[0].model_copy(update={'id':p.packages[1].id}))
                return patch(p).model_copy(update={'upsert_packages':[package]})
            return super().parse(schema,instruction,data)
    provider=Collision()
    with TestClient(create_app(tmp_path,lambda:provider,auth_required=False)) as c:
        _,url=upload(c,data)
        start(c,url)
        p=wait(c,url)
        assert p['jobs'][0]['status']=='failed' and p['current_revision']==1
        details=json.loads(p['jobs'][0]['details'])
        assert provider.calls==['Plan','PlanPatch','PlanPatch']
        assert any('Patch rejected' in e for e in details['validation_errors'])
        checkpoint=c.get(url+'/checkpoints/'+details['checkpoint_id']).json()['data']['plan']
        pids={p['id'] for p in checkpoint['packages']}
        assert all(t['id'] not in pids for p in checkpoint['packages'] for t in p['tasks'])


def test_request_reference_compaction_is_lossless_and_does_not_hide_unknowns(source):
    import pymupdf as fitz
    from backend.pdf import extract
    from backend.planning import compact_source_selectors,expand_source_selectors
    doc=fitz.open()
    page=doc.new_page()
    page.insert_text((40,60),'First source line\nSecond source line\nThird source line')
    grouped=extract(doc.tobytes())
    ids=[p.id for p in grouped.passages]
    p=plan(payload(source))
    t=p.packages[0].tasks[0]
    t.passage_ids=ids+['unknown']
    t.criteria[0].passage_ids=ids[:2]
    p.classifications[0].passage_ids=ids.copy()
    p.dependencies[0].passage_ids=list(reversed(ids))
    before=p.model_dump()
    q=compact_source_selectors(p,grouped)
    assert p.model_dump()==before
    assert q.packages[0].tasks[0].passage_ids[0].startswith('unit:')
    assert 'unknown' in q.packages[0].tasks[0].passage_ids
    assert q.packages[0].tasks[0].criteria[0].passage_ids==ids[:2]
    assert q.dependencies[0].passage_ids==list(reversed(ids))
    assert expand_source_selectors(q,grouped)==p
