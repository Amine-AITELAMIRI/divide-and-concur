"""Contextual wording questions and evidence-bound, revision-specific AI reviews."""
import hashlib
import json
import re
from .models import PlanningIssue, SourceRange


def logical_units(source):
    """Join extraction lines within paragraphs/list items; retain table row context.

    This is analysis-only grouping. Original text, IDs and coordinates never change.
    """
    from .source_context import reading_units
    units, sections = reading_units(source)
    lookup = {p.id: p for p in source.passages}
    blocks = [u for u in units if u['kind'] == 'source_block']
    result = []
    for index, block in enumerate(blocks):
        chunks = []
        for pid in block['passage_ids']:
            text = lookup[pid].text.strip()
            marker = re.match(r'^(?:[•◦▪●*\-]\s*|\d+[a-z]?[.)]\s+)', text)
            if not chunks or marker:
                chunks.append([])
            chunks[-1].append(pid)
        context = list(block['passage_ids'])
        for neighbor in blocks[max(0,index-1):index+2]:
            if neighbor['page'] == block['page']:
                context.extend(neighbor['passage_ids'])
        for row in units:
            if row['kind']=='geometric_row' and set(row['passage_ids']) & set(block['passage_ids']):
                # Preserve header candidates and other cells on this page; row
                # geometry alone cannot prove which row is a semantic header.
                context.extend(pid for other in units if other['kind']=='geometric_row' and other['page']==row['page'] for pid in other['passage_ids'])
        for ids in chunks:
            result.append(dict(ids=ids,context=list(dict.fromkeys(context)),page=block['page'],
                role=sections[ids[0]],text=' '.join(lookup[pid].text.strip() for pid in ids)))
    return result


def fingerprint(rev):
    # Ownership and scores do not change source meaning. Scope, criteria and source
    # classifications do; even a small wording edit invalidates the prior review.
    value=dict(members=len(rev.members),packages=[dict(id=r.id,title=r.title,description=r.description,
        scope=r.scope,selected=r.selected,tasks=[t.model_dump(include={'id','title','origin','necessity','refs','criteria'}) for t in r.tasks])
        for r in rev.requirements if r.category=='assignable'],
        classifications=[c.model_dump() for c in rev.classifications])
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def questions(rev, source):
    """Keyword signals are questions about meaning, not evidence of an omission."""
    from .source_context import is_code_or_label
    classifications = {r.passage_id:c for c in rev.classifications for r in c.refs}
    tasks = [t for r in rev.requirements if r.category=='assignable' for t in r.tasks]
    required = [t for r in rev.requirements if r.category=='assignable' and r.scope=='required' and r.selected for t in r.tasks]
    result=[]
    checklist=False
    def add(kind,unit,message):
        key=hashlib.sha256((source.sha256+kind+'|'.join(unit['ids'])+unit['text']).encode()).hexdigest()[:24]
        if rev.review_decisions.get(key,'').strip():return
        result.append(dict(id='local-'+kind+'-'+key,kind=kind,page=unit['page'],message=message,
            passage_ids=unit['ids'],context_ids=unit['context']))
    for u in logical_units(source):
        text=u['text']
        ids=set(u['ids'])
        if len(text)<100 and re.search(r'^(?:\d+[.)]\s*)?(?:deliverables|submission(?: checklist| requirements)?|what to submit|required outputs|hand.in)\b',text,re.I):
            checklist=True
            continue
        if len(text)<100 and re.search(r'^(?:part \d|bonus|optional|grading|rubric|references|appendix)\b',text,re.I):checklist=False
        if u['role'] in ('background','learning') or is_code_or_label(text):continue
        if re.match(r'^\s*(?:\d+[a-z]?[.)]\s*)?(?:optional|bonus|for example|e\.g\.)(?:\s|:|$)',text,re.I):continue
        submission = re.search(r'\b(statement of who did what|contribution statement|submit\b.+(?:report|notebook|csv|statement|code|zip|PDF))',text,re.I)
        if submission and (not re.search(r'\bteams?\b',text,re.I) or len(rev.members)>1):
            covered={r.passage_id for t in required for c in t.criteria for r in c.refs}
            if not ids<=covered or any(not classifications.get(pid) or classifications[pid].category not in ('required','shared') for pid in ids):
                add('submission',u,f'Page {u["page"]}: distinguish a common submission rule (shared, no separate workload) from a distinct requested deliverable needing source-linked task criteria: {text[:1000]}')
            continue
        signal=re.search(r'^\s*(?:[-•*]\s*|\d+[a-z]?[.)]\s*(?:\([^)]*\)\.?\s*)?)?(?:please\s+)?(?:submit|deliver|document|include|provide|implement|evaluate|compare|measure|repeat|report|plot|use|must|shall)\b',text,re.I)
        signal=signal or re.search(r'\b(?:must|shall|required to)\s+\w',text,re.I)
        noun=checklist and re.search(r'\b(report|notebook|script|code|csv|tables?|figures?|presentation|slides?|statement|archive|files?|demo|video)\b',text,re.I)
        if not signal and not noun:continue
        covered={r.passage_id for t in tasks for c in t.criteria for r in c.refs}
        if any(not classifications.get(pid) or classifications[pid].category=='context' or (classifications[pid].category=='required' and pid not in covered) for pid in ids) or (noun and not ids<=covered):
            add('obligation',u,f'Page {u["page"]}: check whether this passage requests work, is already covered, or is explanatory: {text[:1000]}')
    # Dataset wording is also semantic, even when it resembles a contradiction.
    text=' '.join(p.text for p in source.passages)
    match=re.search(r'Use ([\w -]+) for classification and ([\w -]+) for regression',text,re.I)
    if match:
        classification,regression=(v.strip() for v in match.groups())
        for t in tasks:
            for c in t.criteria:
                if re.search(r'\w+Classifier.*\bon '+re.escape(regression),c.text,re.I) and classification.casefold() not in c.text.casefold():
                    ids=list(dict.fromkeys(r.passage_id for r in c.refs))
                    context=list(dict.fromkeys(ids+[p.id for p in source.passages if classification in p.text or regression in p.text]))
                    add('dataset',dict(ids=ids,context=context,page=next(p.page for p in source.passages if p.id==ids[0]),text=c.text),f'{t.id}: check classifier/regressor dataset scope against the global instructions: {c.text[:1000]}')
                    break
    return result


def reviewed_findings(rev,source):
    signature=fingerprint(rev)
    assessments={r.finding_id:r for r in rev.source_interpretations if r.source_sha256==source.sha256 and r.plan_fingerprint==signature}
    lookup={p.id:p for p in source.passages}
    result=[]
    active=questions(rev,source)
    for q in active:
        assessment=assessments.get(q['id'])
        if assessment and assessment.outcome in ('covered','not_requirement'):continue
        confirmed=assessment and assessment.outcome=='missing'
        reason=assessment.reason if assessment else 'Wording signal only; an unconfirmed interpretation does not block allocation.'
        result.append(PlanningIssue(id=q['id'],kind='coverage',severity='blocking' if confirmed else 'review',
            allocation_impact='blocking' if confirmed else 'advisory',impact_reason=reason,
            message=('Confirmed missing work: ' if confirmed else 'Source note: ')+q['message']+' '+reason,
            refs=[SourceRange(passage_id=pid,start=0,end=len(lookup[pid].text)) for pid in q['passage_ids']]))
    active_ids={q['id'] for q in active}
    for a in assessments.values():
        if a.finding_id not in active_ids and a.outcome in ('missing','uncertain'):
            confirmed=a.outcome=='missing'
            result.append(PlanningIssue(id=a.finding_id,kind='coverage',severity='blocking' if confirmed else 'review',
                allocation_impact='blocking' if confirmed else 'advisory',impact_reason=a.reason,
                message=('Confirmed missing work: ' if confirmed else 'Source note: ')+a.reason,refs=a.evidence))
    return result
