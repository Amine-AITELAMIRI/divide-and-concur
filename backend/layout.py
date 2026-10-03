"""Derived visual order only: original IDs, text, offsets and storage order never change.
Rows describe geometric neighbours, not inferred semantic table headers.
"""
from functools import lru_cache
import json

GENERIC=('Page contains vector graphics or tables','Possible columns or table cells')
def actionable_warnings(source):
    return [w for w in source.warnings if not any(g in w for g in GENERIC)]

def source_layout(source):
    geometry={'sha256':source.sha256,'pages':[p.model_dump(include={'number','width','height'}) for p in source.pages],
        'passages':[p.model_dump(include={'id','page','block','order','text','display_bbox','unreliable','source_kind'}) for p in source.passages],'warnings':source.warnings}
    return _layout(json.dumps(geometry,separators=(',',':')))

@lru_cache(maxsize=16)
def _layout(serialized):
    source=json.loads(serialized)
    ordered=[]
    rows=[]
    findings=[]
    formatting=[]
    formatted_ids=[]
    for page in source['pages']:
        ps=[p for p in source['passages'] if p['page']==page['number']]
        visual=sorted(ps,key=lambda p:(round(p['display_bbox'][1]/3),p['display_bbox'][0],p['order']))
        ordered.extend(p['id'] for p in visual)
        groups=[]
        for p in visual:
            if p.get('source_kind') == 'visual':continue
            b=p['display_bbox']
            middle=(b[1]+b[3])/2
            group=next((g for g in groups[-3:] if abs(g['y']-middle)<3),None)
            if group:group['cells'].append(p)
            else:groups.append({'y':middle,'cells':[p]})
        table=[]
        for g in groups:
            cells=sorted(g['cells'],key=lambda p:p['display_bbox'][0])
            if len(cells)>1 and any(b['display_bbox'][0]-a['display_bbox'][2]>12 for a,b in zip(cells,cells[1:])):
                row={'page':page['number'],'passage_ids':[p['id'] for p in cells]}
                rows.append(row)
                table.extend(row['passage_ids'])
        # Adjacent baseline/size changes can be superscripts or subscripts.
        # Preserve their 2D image instead of flattening the formula into prose.
        math_ids=set()
        for a in visual:
            if a.get('source_kind')=='visual':continue
            ax,ay,ar,ab=a['display_bbox']
            ah=ab-ay
            if any(ch in a['text'] for ch in '∑∫√²³₀₁₂₃'):math_ids.add(a['id'])
            for b in visual:
                if a['id']==b['id'] or b.get('source_kind')=='visual':continue
                bx,by,br,bb=b['display_bbox']
                bh=bb-by
                if ah>0 and 0<bh<ah*.8 and len(b['text'])<=12 and -6<=bx-ar<=8 and min(ab,bb)-max(ay,by)>bh*.5:
                    math_ids.update([a['id'],b['id']])
        if math_ids:
            formatted_ids.extend(p['id'] for p in visual if p['id'] in math_ids)
            findings.append({'id':f'layout-formula-{page["number"]}','page':page['number'],'severity':'info','kind':'formula',
                'message':'Possible formula or shifted baseline. Preserve original visual arrangement and inspect symbols.','passage_ids':sorted(math_ids)})
        if table:
            findings.append({'id':f'layout-table-{page["number"]}','page':page['number'],'severity':'info','kind':'table',
                'message':'Aligned text cells detected. Read them with the original row and column context; relationships are not inferred.','passage_ids':list(dict.fromkeys(table))})
        if [p['id'] for p in ps]!=[p['id'] for p in visual]:
            formatting.append({'page':page['number'],'message':'Display order follows page geometry; original passage identifiers are unchanged.'})
        for p in ps:
            b=p['display_bbox']
            if p['unreliable'] or b[0]<-1 or b[1]<-1 or b[2]>page['width']+1 or b[3]>page['height']+1:
                findings.append({'id':'layout-'+p['id'],'page':p['page'],'severity':'review','kind':'extraction','message':'Text direction, glyphs or page-boundary geometry needs visual review. Do not reconstruct missing text.','passage_ids':[p['id']]})
        # Code-like table cells can be clipped inside a cell far from page edges.
        # Flag an unmatched delimiter as a question; never reconstruct a command.
        import re
        code_fragments=[]
        for block in sorted({p['block'] for p in ps}):
            parts=[p for p in ps if p['block']==block]
            text=' '.join(p['text'] for p in parts)
            if table and re.search(r'\b[A-Za-z]\w*\(',text) and text.count('(')>text.count(')'):
                code_fragments.extend(p['id'] for p in parts)
        if code_fragments:
            findings.append({'id':f'layout-code-{page["number"]}','page':page['number'],'severity':'review','kind':'code_boundary',
                'message':'Code-like table fragments have unmatched opening parentheses. Check for clipped cells or continuations; missing commands must not be reconstructed.','passage_ids':code_fragments})
        # Repeated parallel cells may be either a table or independent columns.
        if sum(sum(len(p['text'])>35 for p in g['cells'])>=2 for g in groups)>=3:
            findings.append({'id':f'layout-columns-{page["number"]}','page':page['number'],'severity':'review','kind':'reading_order','message':'Parallel text regions may be columns or a table. Check reading sequence and row/column relationships on this page.','passage_ids':list(dict.fromkeys(table))})
    warnings=[w for w in source['warnings'] if not any(g in w for g in GENERIC)]
    for i,w in enumerate(warnings):
        import re
        match=re.match(r'Page (\d+):',w)
        findings.append({'id':f'extraction-{i}','page':int(match[1]) if match else 1,'severity':'review','kind':'extraction','message':w,'passage_ids':[]})
    return {'version':'geometry-v1','source_sha256':source['sha256'],'passage_order':ordered,'rows':rows,'formatted_passage_ids':formatted_ids,'findings':findings,'formatting':formatting,
        'note':'Geometric neighbours are review aids, not proof of reading order or semantic completeness.'}


def review_key(source,finding):
    return 'layout-v1:'+source.sha256+':'+finding['id']

def layout_review_errors(rev,source):
    errors=[]
    for f in source_layout(source)['findings']:
        assessment=visual_assessment(rev,source,f)
        if assessment:
            if assessment.outcome=='blocking' and not rev.review_decisions.get(review_key(source,f),'').strip():
                errors.append(f"Page {f['page']}: {assessment.observation}")
        elif f['severity']=='review' and f['id'].startswith('layout-') and not rev.review_decisions.get(review_key(source,f),'').strip():
            errors.append(f"Page {f['page']}: {f['message']}")
    return errors


def visual_assessment(rev,source,finding):
    matches=[a for a in rev.visual_assessments if a.source_sha256==source.sha256 and a.finding_id==finding['id'] and a.page==finding['page']]
    return matches[0] if len(matches)==1 else None


def reviewed_layout(rev,source):
    import copy
    layout=copy.deepcopy(source_layout(source))
    for f in layout['findings']:
        assessment=visual_assessment(rev,source,f)
        if assessment:f['automatic_review']=assessment.model_dump()
    return layout
