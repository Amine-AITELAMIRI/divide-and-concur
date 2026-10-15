import json
import pytest
from backend.semantic_plan import registry,schema_for,convert,request_data
from backend.planning import payload,resolve,apply_patch
from backend.source_ledger import completion_errors
from tests.planning_fixtures import plan
from tests.fixtures import manual_revision,FixtureProvider
from tests.test_drafts import upload,start,wait
from fastapi.testclient import TestClient
from backend.app import create_app


def response_for(source):
    p=plan(payload(source))
    selectors,blocks=registry(source)
    indices={s:i for i,s in enumerate(selectors)}
    refs=lambda ids:[indices[s] for s in ids]
    packages=[]
    for i,pkg in enumerate(p.packages):
        tasks=[]
        for task in pkg.tasks:
            t=task.model_dump()
            t.pop('id')
            t['sources']=refs(t.pop('passage_ids'))
            for criterion in t['criteria']:criterion['sources']=refs(criterion.pop('passage_ids'))
            tasks.append(t)
        q=pkg.model_dump()
        q.pop('id')
        q['tasks']=tasks
        q['completion_explanation']='Requires the listed artifacts, otherwise independent.'
        q['prerequisites']=[{'work_group':next(x.title for x in p.packages if x.id==d.source),'sources':refs(d.passage_ids),**{k:getattr(d,k) for k in ('kind','blocking','explanation','artifact')}} for d in p.dependencies if d.target==pkg.id]
        packages.append(q)
    categories={pid:c.category for c in p.classifications for pid in c.passage_ids}
    return dict(packages=packages,source_categories={str(indices[u['id']]):categories[u['passage_ids'][0]] for u in blocks},issues=[],assumptions=p.assumptions,visual_reviews={},summary='Reviewed against original')


def test_identity_reference_and_graph_compilation(source):
    raw=response_for(source)
    original=json.dumps(raw,sort_keys=True)
    result=convert(schema_for(source).model_validate(raw),source)
    tasks=[t for p in result.packages for t in p.tasks]
    assert not {t.id for t in tasks}&{p.id for p in result.packages}
    assert len({t.id for t in tasks})==len(tasks)
    assert not completion_errors(result)
    assert not resolve(result,source,manual_revision(source))[1]
    assert convert(schema_for(source).model_validate(raw),source)==result
    assert json.dumps(raw,sort_keys=True)==original
    assert all(pid in {p.id for p in source.passages} for t in tasks for pid in t.passage_ids)
    revised=apply_patch(result,convert(schema_for(source).model_validate(raw),source,result))
    assert revised==result


def test_complete_review_reorders_and_removes_groups_without_stale_links(source):
    raw=response_for(source)
    schema=schema_for(source)
    original=convert(schema.model_validate(raw),source)
    raw['packages'].reverse()
    reordered=convert(schema.model_validate(raw),source)
    patched=apply_patch(original,convert(schema.model_validate(raw),source,original))
    assert patched==reordered
    assert not completion_errors(patched)
    assert not resolve(patched,source,manual_revision(source))[1]
    # Removing a group must remove its old identity and links, not merge with it.
    raw['packages']=raw['packages'][:1]
    raw['packages'][0]['prerequisites']=[]
    shortened=convert(schema.model_validate(raw),source)
    patched=apply_patch(reordered,convert(schema.model_validate(raw),source,reordered))
    assert patched==shortened
    assert len(patched.packages)==1 and not patched.dependencies
    # Omitting actual work remains a validation failure; compilation does not
    # invent missing tasks or reclassify obligations to make the plan pass.
    assert resolve(patched,source,manual_revision(source))[1]


@pytest.mark.parametrize('defect',['source','package','self','category','invented_id','ambiguous_title'])
def test_bad_selections_fail_instead_of_fabricating_references(source,defect):
    raw=response_for(source)
    if defect=='source':raw['packages'][0]['tasks'][0]['sources']=[99999]
    if defect=='package':raw['packages'][2]['prerequisites'][0]['work_group']='Unknown group'
    if defect=='self':raw['packages'][2]['prerequisites'][0]['work_group']=raw['packages'][2]['title']
    if defect=='category':raw['source_categories'].pop(next(iter(raw['source_categories'])))
    if defect=='invented_id':raw['packages'][0]['tasks'][0]['id']='wrong'
    if defect=='ambiguous_title':raw['packages'][1]['title']='  '+raw['packages'][0]['title'].upper()+'  '
    with pytest.raises(ValueError):convert(schema_for(source).model_validate(raw),source)


def test_full_source_is_present_in_request(source):
    original=payload(source)
    original['passages'][0]['text']=source.passages[0].id
    converted=request_data(original,source)
    selectors,_=registry(source)
    assert [p['text'] for p in converted['passages']]==[p['text'] for p in original['passages']]
    assert [selectors[p['id']] for p in converted['passages']]==[p['id'] for p in original['passages']]
    assert [p['bbox'] for p in converted['passages']]==[p['bbox'] for p in original['passages']]


@pytest.mark.parametrize('defect',['unknown_finding','missing_finding','wrong_page'])
def test_visual_assessments_cannot_invent_or_misplace_finding_links(source,defect):
    raw=response_for(source)
    findings=payload(source)['layout_findings']
    assert findings
    pages=sorted({f['page'] for f in findings})
    schema=schema_for(source,pages)
    raw['visual_reviews']={str(n):dict(observation='Original inspected',needs_review=False,finding_assessments={f['id']:dict(outcome='clear',observation='Headers and cells readable') for f in findings if f['page']==n}) for n in pages}
    valid=convert(schema.model_validate(raw),source)
    assert {(v.page,a.finding_id) for v in valid.visual_reviews for a in v.finding_assessments}=={(f['page'],f['id']) for f in findings}
    page=str(pages[0])
    assessments=raw['visual_reviews'][page]['finding_assessments']
    if defect=='unknown_finding':assessments['made-up']=next(iter(assessments.values()))
    elif defect=='missing_finding':assessments.pop(next(iter(assessments)))
    else:raw['visual_reviews']['999']=raw['visual_reviews'].pop(page)
    with pytest.raises(ValueError):schema.model_validate(raw)


@pytest.mark.parametrize('repair',[False,True,'selection','repeat_selection','after_selection'])
def test_production_semantic_generation_without_manual_edits(tmp_path,data,source,repair):
    class Semantic(FixtureProvider):
        semantic_plan_protocol=True
        source_ledger_protocol=True
        def parse(self,schema,instruction,data):
            self.calls.append(schema.__name__)
            assert 'upsert_packages' not in instruction and 'replacements ONLY' not in instruction
            if schema.__name__=='SemanticPlan':assert 'COMPLETE semantic plan' in instruction
            raw=response_for(source)
            if repair is True and len(self.calls)==2 or repair=='after_selection' and len(self.calls)==3:
                key=next(k for k,v in raw['source_categories'].items() if v=='required')
                raw['source_categories'][key]='optional'
            if repair in ('selection','repeat_selection','after_selection') and (len(self.calls)==1 or repair=='repeat_selection'):
                raw['packages'][2]['prerequisites'][0]['work_group']='Unknown group'
            # Fixture has no layouts needing actual visual review.
            raw['visual_reviews']={str(n):dict(observation='Fixture inspected',needs_review=False,finding_assessments={f['id']:dict(outcome='clear',observation='Readable fixture') for f in data['layout_findings'] if f['page']==n}) for n in data.get('visual_review_pages',[])}
            if schema.__name__=='SemanticReview':
                if repair is True and len(self.calls)==3:
                    assert any('source is classified optional' in e and 'existing evidence is cited by' in e for e in data['validation_errors'])
                from tests.test_semantic_review import empty_review
                delta=empty_review(schema)
                delta['wording_reviews']={q['question']:dict(outcome='uncertain',reason='Fixture leaves submission ownership for contextual review.',evidence=q['sources'],requirement_sources=[]) for q in data.get('wording_questions',[])}
                key=next(k for k,v in response_for(source)['source_categories'].items() if v=='required')
                if repair is True or repair=='after_selection':
                    delta['category_updates']=[{'source':int(key),'category':raw['source_categories'][key]}]
                return schema.model_validate(delta)
            return schema.model_validate(raw)
    provider=Semantic()
    with TestClient(create_app(tmp_path,lambda:provider,auth_required=False)) as c:
        _,url=upload(c,data)
        start(c,url)
        result=wait(c,url)
        if repair in ('repeat_selection','after_selection'):
            assert result['jobs'][0]['status']=='failed'
            assert result['current_revision']==1
            assert len(provider.calls)==(2 if repair=='repeat_selection' else 3)
            assert result['source']['passages']
            return
        assert result['jobs'][0]['status']=='completed',result['jobs'][0]
        assert result['current_revision']==2
        assert provider.calls==(['SemanticPlan','SemanticPlan','SemanticReview'] if repair=='selection' else ['SemanticPlan','SemanticReview']+(['SemanticReview'] if repair else []))
        assert len([r for r in result['revision']['requirements'] if r['category']=='assignable'])==len(response_for(source)['packages'])
        assert all(i['allocation_impact']=='advisory' for i in result['source_checks'])
