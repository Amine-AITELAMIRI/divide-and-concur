from pathlib import Path
import pymupdf as fitz
from backend.models import SourceRange, Requirement, Dependency, Revision, Member, COLORS
from backend.ai import Understanding, Candidates, Candidate, Assignment, Review, CandidateReview, Bundle


def self_contained_assignment_pdf():
    """Known source-only fixture for a real-provider upload/export check."""
    doc=fitz.open()
    page=doc.new_page()
    lines=[
        ('Statistics Lab | Synthetic Team Assignment',18),
        ('Shared instructions',13),
        ('Submit one ZIP containing the two scripts and a PDF report.',11),
        ('Use only the data printed below. No external dataset or class files are needed.',11),
        ('Either Python or R is allowed; one implementation of each script is sufficient.',11),
        ('Dataset A: 2, 4, 6, 8, 10',11),
        ('Dataset B: 1, 1, 2, 3, 8',11),
        ('1. Summary statistics',13),
        ('Implement a script that computes the mean, median and range of both datasets.',11),
        ('Test its results against calculations by hand. Print a labeled results table.',11),
        ('2. Distribution charts',13),
        ('Implement a separate script that produces a frequency bar chart for each dataset.',11),
        ('Label both axes and dataset names. Save each chart as a PNG.',11),
        ('Verify the frequencies add to five observations in each chart.',11),
    ]
    y=55
    for line,size in lines:
        page.insert_text((42,y),line,fontsize=size)
        y+=39
    page=doc.new_page()
    y=55
    for line,size in [
        ('3. Comparison and submission',15),
        ('Write a one-page PDF comparing the two datasets using both scripts outputs.',11),
        ('Include the statistics table and both charts; explain the effect of the largest value.',11),
        ('List team member names and actual contributions at the top.',11),
        ('Include both scripts and the report in the submitted ZIP.',11),
        ('Grading criteria',13),
        ('Correct calculations: 40%; readable charts: 35%; comparison and packaging: 25%.',11),
        ('No optional extensions are required.',11),
    ]:
        page.insert_text((42,y),line,fontsize=size)
        y+=42
    return doc.tobytes()


def assignment_pdf():
    doc=fitz.open()
    page=doc.new_page(width=595,height=842)
    page.insert_text((46,60),"Research Methods | Team Assignment",fontsize=19)
    page.insert_text((46,100),"Shared: Submit one PDF by November 10. Cite all external sources.",fontsize=11)
    page.insert_text((46,145),"1. Design the data collection protocol and define inclusion criteria.",fontsize=11)
    page.insert_text((46,183),"2. Implement and test the preprocessing pipeline.",fontsize=11)
    page.insert_text((46,221),"3. Evaluate the pipeline using the protocol from requirement 1.",fontsize=11)
    page.insert_text((46,259),"4. Write the results discussion and final limitations section.",fontsize=11)
    page.insert_text((46,305),"Use the supplied dataset.",fontsize=11)
    page.insert_text((46,342),"Use the supplied dataset.",fontsize=11)
    page.insert_text((46,395),"Supporting context: The dataset contains anonymized measurements.",fontsize=10)
    page.draw_line((46,420),(548,420),color=(.6,.7,.65))
    page.insert_text((46,455),"Scoring rubric",fontsize=13)
    page.insert_text((46,485),"Protocol",fontsize=11)
    page.insert_text((330,485),"30 points",fontsize=11)
    page.insert_text((46,510),"Evaluation",fontsize=11)
    page.insert_text((330,510),"40 points",fontsize=11)
    page.insert_text((46,550),"Formula: loss = (prediction - observation)^2",fontsize=11)
    return doc.tobytes()


def geometry_pdf(rotation=0,crop=False):
    doc=fitz.open()
    p=doc.new_page(width=600,height=800)
    p.insert_text((80,120),"REPEATED PHRASE",fontsize=16)
    p.insert_text((80,220),"REPEATED PHRASE",fontsize=16)
    p.insert_text((80,270),"A multiline requirement begins here",fontsize=12)
    p.insert_text((80,290),"and continues on another source line.",fontsize=12)
    # Real vector formula layout: script remains on its own baseline.
    p.insert_text((80,340),"E = mc",fontsize=14)
    p.insert_text((123,333),"2",fontsize=8)
    p.draw_rect(fitz.Rect(75,380,480,455),color=(.5,.5,.5))
    p.insert_text((85,400),"Numbered list 1. Design",fontsize=11)
    p.insert_text((290,400),"Column B: Test",fontsize=11)
    p.insert_text((85,430),"Numbered list 2. Analyze",fontsize=11)
    p.insert_text((290,430),"Column B: Report",fontsize=11)
    if crop:
        p.set_cropbox(fitz.Rect(40,50,560,750))
    p.set_rotation(rotation)
    p=doc.new_page(width=600,height=800)
    p.insert_text((80,120),"Multipage continuation of the same requirement.",fontsize=12)
    return doc.tobytes()


def members():
    return [Member(id="m1",name="Amine",target=60,color=COLORS[0]),Member(id="m2",name="Jordan",target=40,color=COLORS[1])]


def manual_revision(source):
    # Alternate owners so a manual revision has a plausible split.
    reqs=[]
    for i,p in enumerate(source.passages):
        owner="m1" if i%2==0 else "m2"
        reqs.append(Requirement(id=f"r{i}",refs=[SourceRange(passage_id=p.id,start=0,end=len(p.text))],category="assignable",owner=owner,needs_review=False))
    return Revision(members=members(),requirements=reqs,extraction_acknowledged=True)


class FixtureProvider:
    """Only injected by tests/evaluation; never selectable in production UI."""
    def __init__(self, defect=None):
        self.calls=[]
        self.defect=defect
        self.understanding=None
    def parse(self,schema,instruction,payload):
        self.calls.append(schema.__name__)
        if self.defect=="failure":
            from backend.ai import AnalysisError
            raise AnalysisError("Mock provider connection failed.")
        from backend.planning import Plan, PlanPatch
        from .planning_fixtures import plan, patch
        if schema is Plan:
            assert 'members' not in payload
            result=plan(payload)
            if self.defect in ('invalid','repair'):result.classifications[0].passage_ids=['does-not-exist']
            return result
        if schema is PlanPatch:
            assert 'members' not in payload
            result=patch(Plan.model_validate(payload['plan']))
            if self.defect=='repair' and self.calls.count('PlanPatch')>1:
                record=Plan.model_validate(payload['plan']).classifications[0]
                record.passage_ids=[payload['passages'][0]['id']]
                result.upsert_classifications=[record]
            return result
        from backend.drafts import Draft, Package, DraftDeliverable, DraftDependency, Repair, Audit
        if schema is Draft:
            packages=[]
            for i,p in enumerate(payload['passages']):
                text=p['text']
                cat='assignable' if text[:2] in ['1.','2.','3.','4.'] else 'shared' if text.startswith(('Shared:','Use the supplied')) else 'context'
                owner=payload['members'][0 if text.startswith(('1.','3.')) else -1]['id'] if cat=='assignable' else None
                packages.append(Package(id=f'r{i}',title=text[:100],description=text,category=cat,owner=owner,effort=1 if cat=='assignable' else 0,
                    passage_ids=[p['id']],deliverables=[DraftDeliverable(text=text,passage_ids=[p['id']])] if cat=='assignable' else []))
            first=next(p for p in packages if p.title.startswith('1.'))
            third=next(p for p in packages if p.title.startswith('3.'))
            draft=Draft(packages=packages,dependencies=[DraftDependency(source=first.id,target=third.id,kind='stated',explanation='Evaluation uses the protocol required by the source.',passage_ids=third.passage_ids)],notes=['Protocol and evaluation stay together to reduce handoffs.'])
            if self.defect in ('invalid','repair'):draft.packages[0].passage_ids=['does-not-exist']
            return draft
        if schema is Repair:
            draft=Draft.model_validate(payload['draft'])
            p=draft.packages[0].model_copy(deep=True)
            p.passage_ids=[payload['passages'][0]['id']]
            return Repair(upsert_packages=[p],remove_package_ids=[],dependencies=draft.dependencies,notes=draft.notes)
        if schema is Audit:
            return Audit(findings=[],summary='No concerns in this deterministic fixture.')
        if schema is Understanding:
            reqs=[]
            for i,p in enumerate(payload["passages"]):
                text=p['text']
                cat='assignable' if text[:2] in ['1.','2.','3.','4.'] else 'shared' if text.startswith(('Shared:','Use the supplied')) else 'context'
                reqs.append(Requirement(id=f"r{i}",refs=[SourceRange(passage_id=p['id'],start=0,end=p['length'])],category=cat,
                    effort=[3,2,5,2][int(text[0])-1] if cat=='assignable' else 1, inseparable=cat=='assignable'))
            first=next(r for r,p in zip(reqs,payload['passages']) if p['text'].startswith('1.'))
            third=next(r for r,p in zip(reqs,payload['passages']) if p['text'].startswith('3.'))
            dep=Dependency(source=first.id,target=third.id,kind='stated',explanation='Evaluation uses the protocol required by the source.',refs=third.refs)
            self.understanding=Understanding(requirements=reqs,dependencies=[dep],caveats=['Protocol and evaluation stay together to reduce handoffs.'])
            if self.defect in ('invalid','repair'):
                self.understanding.requirements[0].refs[0].passage_id='does-not-exist'
            return self.understanding
        if schema is Candidates:
            ids=[r.id for r in self.understanding.requirements if r.category=='assignable']
            mids=[m['id'] for m in payload['members']]
            candidates=[Candidate(id='coherent',rationale='Protocol and evaluation form one work package.',assignments=[Assignment(requirement_id=rid,member_id=mids[0] if i%2==0 else mids[1]) for i,rid in enumerate(ids)]),
                Candidate(id='split',rationale='Alternative division has a handoff.',assignments=[Assignment(requirement_id=rid,member_id=mids[i//2]) for i,rid in enumerate(ids)]),
                Candidate(id='alternative',rationale='Alternative coherent grouping.',assignments=[Assignment(requirement_id=rid,member_id=mids[1] if i%2==0 else mids[0]) for i,rid in enumerate(ids)])]
            return Candidates(candidates=candidates)
        if schema is Review:
            return Review(omissions=[],source_fidelity_issues=[],candidates=[CandidateReview(candidate_id=c['id'],coherence_penalty=0 if c['id']=='coherent' else 1,unnecessary_dependency_penalty=0 if c['id']=='coherent' else 1,issues=[]) for c in payload['proposal']['divisions']['candidates']])
        if schema is Bundle:
            bundle=Bundle.model_validate(payload['proposal'])
            if self.defect=='repair':
                bundle.understanding.requirements[0].refs[0].passage_id=payload['passages'][0]['id']
            return bundle
        raise AssertionError(schema)
