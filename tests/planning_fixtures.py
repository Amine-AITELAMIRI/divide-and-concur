from backend.planning import VisualReview,Plan,PlanPatch,WorkPackage,Task,Classification,Edge
from backend.models import Scores,Estimate,ComputeDemand
from backend.drafts import DraftDeliverable


def scores(points=3):
    return Scores(**{name:Estimate(low=max(0,points-1) if name=='implementation' else 0,likely=points if name=='implementation' else 0,high=points+1 if name=='implementation' else 0,rationale='Routine implementation; shared setup reused.' if name=='implementation' else 'Included in implementation for this tiny fixture.') for name in Scores.model_fields})


def plan(payload):
    packages=[]
    classifications=[]
    for i,p in enumerate(payload['passages']):
        text=p['text']
        work=text[:2] in ['1.','2.','3.','4.']
        category='required' if work else 'shared' if text.startswith(('Shared:','Use the supplied')) else 'context'
        tid=f't{i}'
        pid=f'r{i}'
        if work:
            task=Task(id=tid,title=text,origin='stated',necessity='Assignment requirement',passage_ids=[p['id']],criteria=[DraftDeliverable(text=text,passage_ids=[p['id']])],scores=scores(3 if text.startswith(('1.','3.')) else 2),compute=ComputeDemand())
            packages.append(WorkPackage(id=pid,title=text,description=text,scope='required',alternative_group=None,inseparable=True,tasks=[task]))
        classifications.append(Classification(id=f'c{i}',category=category,passage_ids=[p['id']],task_ids=[tid] if work else [],summary=text))
    first=next(p for p in packages if p.title.startswith('1.'))
    third=next(p for p in packages if p.title.startswith('3.'))
    return Plan(visual_reviews=[VisualReview(page=n,observation="Synthetic fixture page checked",needs_review=False,finding_assessments=[dict(finding_id=f["id"],outcome="clear",observation="Synthetic fixture cells remain readable") for f in payload.get("layout_findings",[]) if f["page"]==n]) for n in payload.get("visual_review_pages",[])],packages=packages,classifications=classifications,dependencies=[Edge(source=first.id,target=third.id,kind='stated',explanation='Evaluation uses the protocol required by the source.',passage_ids=third.tasks[0].passage_ids,artifact='Protocol and inclusion criteria')],issues=[],assumptions=['Protocol and evaluation stay together to reduce handoffs.'])


def patch(p):
    return PlanPatch(visual_reviews=p.visual_reviews,upsert_packages=[],remove_package_ids=[],upsert_classifications=[],remove_classification_ids=[],dependencies=p.dependencies,issues=p.issues,assumptions=p.assumptions,summary='Protocol and evaluation stay together to reduce handoffs.')
