"""Offline gold-response plumbing evaluation by default. --live explicitly calls the selected provider.
No model-quality claim is inferred from the deterministic gold provider.
"""
import argparse
import asyncio
import json
from pathlib import Path
import pymupdf as fitz
from backend.ai import provider_info
from backend.async_provider import AsyncProvider
from backend.drafts import Draft, Package, DraftDeliverable, DraftDependency, payload, resolve
from backend.models import Requirement, SourceRange, Revision, Member, Dependency, COLORS
from backend.pdf import extract
from backend.validation import validate,metrics
ROOT=Path(__file__).resolve().parent.parent

class GoldProvider:
    def __init__(self,case): self.case=case
    def parse(self,schema,instruction,data):
        packages=[]
        for i,line in enumerate(self.case['lines']):
            pid=data['passages'][i]['id'];assigned=line['category']=='assignable'
            packages.append(Package(id=f'r{i}',title=line['text'][:160],description=line['text'],category=line['category'],
                owner=data['members'][line['owner']]['id'] if assigned else None,effort=line.get('effort',1) if assigned else 0,
                passage_ids=[pid],context_ids=[data['passages'][j]['id'] for j in line.get('context_lines',[])],
                deliverables=[DraftDeliverable(text=line['text'],passage_ids=[pid])] if assigned else [],inseparable=line.get('inseparable',False)))
        deps=[DraftDependency(source=f"r{d['source_line']}",target=f"r{d['target_line']}",kind=d['kind'],explanation=d['explanation'],
             passage_ids=[data['passages'][d['target_line']]['id']] if d['kind']=='stated' else []) for d in self.case['dependencies']]
        return Draft(packages=packages,dependencies=deps,notes=['Fixture-authored draft; plumbing check only.'])

async def live_draft(provider,data):
    try:
        async with asyncio.timeout(120):
            return await provider.parse(Draft,'Generate one complete source-linked work division.',data)
    finally:
        await provider.close()

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live',action='store_true',help='Explicitly call the configured provider using its server credential; account quotas/billing apply.')
    parser.add_argument('--case',help='Evaluate a single case ID')
    parser.add_argument('--provider',choices=['gemini','openai'],help='Provider for explicit --live evaluations (otherwise uses ORGANIZER_PROVIDER).')
    args=parser.parse_args()
    if args.live:
        from dotenv import load_dotenv
        load_dotenv(ROOT/'.env.local',override=False)
    cases=json.loads((ROOT/'evaluation'/'cases.json').read_text())
    out=ROOT/'output'/'evaluation'/('live' if args.live else 'mock')
    out.mkdir(parents=True,exist_ok=True)
    report=[]
    for case in cases:
        if args.case and case['id']!=args.case: continue
        doc=fitz.open();page=doc.new_page()
        for i,line in enumerate(case['lines']):page.insert_text((40,60+i*40),line['text'],fontsize=11)
        data=doc.tobytes();doc.close()
        path=out/(case['id']+'.pdf');path.write_bytes(data);source=extract(data)
        base=Revision(members=[Member(id=f'm{i}',name=m['name'],target=m['target'],color=COLORS[i]) for i,m in enumerate(case['members'])],requirements=[],extraction_acknowledged=True)
        provider=AsyncProvider(provider_info(args.provider)["id"]) if args.live else GoldProvider(case)
        try:
            inputs=payload(source,base)
            draft=asyncio.run(live_draft(provider,inputs)) if args.live else provider.parse(Draft,'',inputs)
            revision,errors=resolve(draft,source,base)
            details={'operation':'generate','draft':draft.model_dump(),'validation_errors':errors}
            if errors: raise ValueError('Draft failed local validation: '+'; '.join(errors))
            discrepancies=[]
            for p,line in zip(source.passages,case['lines']):
                categories={r.category for r in revision.requirements for ref in r.refs if ref.passage_id==p.id}
                if categories!={line['category']}:discrepancies.append({'passage':p.id,'expected_category':line['category'],'actual':sorted(categories)})
            result={'id':case['id'],'mechanical_errors':validate(revision,source,final=True),'category_discrepancies':discrepancies,'metrics':metrics(revision),'human_checks':case['human_checks'],'human_review':'pending'}
            (out/(case['id']+'.revision.json')).write_text(revision.model_dump_json(indent=2))
            (out/(case['id']+'.pipeline.json')).write_text(json.dumps(details,indent=2))
        except Exception as exc:
            from backend.ai import AnalysisError
            result={'id':case['id'],'error':str(exc) if isinstance(exc,AnalysisError) else type(exc).__name__,'human_review':'pending'}
        report.append(result)
    if not report:raise SystemExit('Unknown evaluation case.')
    (out/'report.json').write_text(json.dumps({'mode':'live' if args.live else 'gold mock','live_quality_verified':False,'cases':report},indent=2))
    print(f"{len(report)} cases; {'live provider' if args.live else 'gold mock provider (plumbing only)'}; report: {out/'report.json'}")
    if any(r.get('error') or r.get('mechanical_errors') or r.get('category_discrepancies') for r in report):raise SystemExit(1)

if __name__=='__main__':main()
