"""Structural evidence failures block; wording signals require contextual review."""
from .models import PlanningIssue,SourceRange
from .source_context import is_code_or_label
from .source_interpretation import reviewed_findings


def source_checks(rev,source):
    if rev.format_version!=3:return []
    findings=[]
    tasks=[t for r in rev.requirements if r.category=='assignable' for t in r.tasks]
    cited={ref.passage_id for t in tasks for ref in t.refs+[r for c in t.criteria for r in c.refs]}
    classifications={ref.passage_id:c for c in rev.classifications for ref in c.refs}
    for p in source.passages:
        c=classifications.get(p.id)
        if c and c.category=='required' and p.id not in cited and not is_code_or_label(p.text) and p.text.strip() not in ('•','◦','▪','●'):
            siblings=any(q.page==p.page and q.block==p.block and q.id in cited for q in source.passages)
            kind='continuation' if siblings else 'uncited'
            findings.append(PlanningIssue(id='local-'+kind+'-'+p.id,kind='coverage',severity='blocking',allocation_impact='blocking',
                message=f'Page {p.page}: required source has no task evidence: {p.text}',task_ids=c.task_ids,
                refs=[SourceRange(passage_id=p.id,start=0,end=len(p.text))]))
    return findings+reviewed_findings(rev,source)
