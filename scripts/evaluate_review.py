"""Offline representative mechanics evaluation. No provider calls or quality claims."""
import json
from pathlib import Path
import pymupdf as fitz
from backend.pdf import extract
from backend.layout import source_layout
from backend.source_review import source_checks
from backend.models import Member,Revision,Requirement,PlannedTask,SourceRange,Deliverable,SourceClassification,ComputeDemand,Dependency,COLORS
from backend.allocation import allocate
from backend.validation import metrics
from tests.planning_fixtures import scores

CASES=[
 ('research report',1,['Submit the reproducible notebook.','Report uncertainty and limitations.','Include the source citations.']),
 ('software build',2,['Implement the data importer.','Test malformed inputs.','Submit the source code and user guide.','Provide an integration demo.']),
 ('laboratory study',3,['Use Dataset Alpha for classification and Dataset Beta for regression.','Repeat each experiment with five seeds.','Plot validation accuracy.','Report regression error.','Submit tables as CSV.','Include the calibration procedure.']),
 ('design project',4,['Provide user research evidence.','Compare two prototype designs.','Evaluate accessibility.','Submit the design files.','Include a contribution statement.','Report usability limitations.','Deliver a demonstration.','Document the handoff.']),
 ('large team',8,['Implement module '+str(i)+'.' for i in range(8)])]

def evaluate():
    rows=[]
    for name,n,texts in CASES:
        doc=fitz.open();page=doc.new_page()
        # Intentional storage/visual mismatch.
        for i,text in reversed(list(enumerate(texts))):page.insert_text((40,60+i*38),text,fontsize=10)
        src=extract(doc.tobytes());layout=source_layout(src)
        packages=[];classes=[]
        for i,p in enumerate(src.passages):
            ref=SourceRange(passage_id=p.id,start=0,end=len(p.text));tid='t'+str(i)
            task=PlannedTask(id=tid,title=p.text,origin='stated',necessity='Required source instruction',refs=[ref],criteria=[Deliverable(text=p.text,refs=[ref])],scores=scores(([8,3,5,2] if n==2 else [3,8,3,5,3,2] if n==3 else [3,5,8,2] if n==4 else [3])[i % (4 if n in (2,4) else 6 if n==3 else 1)]),compute=ComputeDemand())
            packages.append(Requirement(id='p'+str(i),title=p.text,description=p.text,category='assignable',tasks=[task],refs=[ref],effort=task.scores.total()))
            classes.append(SourceClassification(id='c'+str(i),category='required',refs=[ref],task_ids=[tid],summary=p.text))
        rev=Revision(format_version=3,members=[Member(id='m'+str(i),name='Member '+str(i+1),color=COLORS[i],target=100/n) for i in range(n)],requirements=packages,classifications=classes,
            dependencies=[Dependency(source='p'+str(i),target='p'+str(i+1),kind='inferred',explanation='Fixture artifact handoff',artifact='Module results') for i in range(len(packages)-1)])
        clean=source_checks(rev,src)
        broken=rev.model_copy(deep=True);broken.classifications[0].category='context';broken.classifications[0].task_ids=[];broken.requirements[0].tasks[0].criteria[0].refs=[broken.requirements[1].refs[0]]
        findings=source_checks(broken,src)
        assigned=allocate(rev);m=metrics(assigned)
        rows.append({'case':name,'members':n,'obligations':len(texts),'clean_findings':len(clean),'seeded_omission_detected':bool(findings),'visual_first_line':next(p.text for p in src.passages if p.id==layout['passage_order'][0]),'all_active_owned':all(r.owner for r in assigned.requirements),'handoffs':len(m['handoffs']),'shares':[w['estimated'] for w in m['workloads']],'within_tolerance':assigned.allocation['within_tolerance'],'method':assigned.allocation['method'],'deterministic':assigned==allocate(rev)})
    return {'mode':'deterministic offline fixtures, no AI quality measurement','cases':rows}

if __name__=='__main__':
    result=evaluate();out=Path('output/qa/representative-evaluation.json');out.parent.mkdir(parents=True,exist_ok=True);out.write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2))
