import {useEffect, useLayoutEffect, useMemo, useRef, useState} from 'react';
import {ArrowLeft, ArrowRight, ArrowUpRight, ChevronLeft, ChevronRight, Download, Maximize2, X} from 'lucide-react';
import type {Dependency, Member, Project, Ref, Requirement, Revision} from './types';
import {quote} from './types';
import {paragraphGroups,taskPresentation,highlightSegments,formattedPassageIds,orderedRefs,type SourceLayout} from './sourcePresentation';

export type ViewRequirement = Requirement & {highlight_refs?: Ref[]};
type Source = Project['source'];
type Props = {
  detailOnly?:boolean; focusedTaskId?:string; initialShared?:boolean;
  compact?:boolean;
  deadline?: string|null; onReassign?:(task:Requirement,owner:string)=>void; saving?:boolean;
  name: string; source: Source; members: Member[]; requirements: ViewRequirement[];
  dependencies: Dependency[]; order?: string[]; layout?:SourceLayout; initialMemberId?: string;
  pageUrl: (page: number) => string; sourceUrl: string; revisionKey: string;
  onEdit?: (task: Requirement) => void; onMemberChange?: (id: string) => void;
  onDownload?: (member: Member) => void; downloadBusy?: boolean;
};

export function DeadlineBadge({value}:{value?:string|null}) {
  if(!value)return null;
  const date=new Date(value+'T12:00:00Z');
  return <time className="index-deadline" dateTime={value}>Due {new Intl.DateTimeFormat('en-US',{month:'short',day:'numeric',year:'numeric',timeZone:'UTC'}).format(date)}</time>;
}

export function displayQuad(quad: number[][], page: {width:number;height:number;rotation:number}) {
  return [quad[0],quad[1],quad[3],quad[2]].map(([x,y]) => page.rotation===90 ? [page.width-y,x] : page.rotation===180 ? [page.width-x,page.height-y] : page.rotation===270 ? [y,page.height-x] : [x,y]);
}

// Match the export's assigned_ranges: shared rules and context are not owned work.
export function withHighlightRefs(revision: Revision): ViewRequirement[] {
  const excluded = revision.format_version===3
    ? (revision.classifications || []).filter(c=>c.category==='shared'||c.category==='context').flatMap(c=>c.refs)
    : revision.requirements.filter(r=>r.category!=='assignable').flatMap(r=>r.refs);
  return revision.requirements.map(r=>({...r,highlight_refs:r.category!=='assignable'?[]:r.refs.flatMap(ref=>{
    let spans=[ref];
    for(const other of excluded){
      if(other.passage_id!==ref.passage_id)continue;
      spans=spans.flatMap(s=>[{...s,end:Math.min(s.end,other.start)},{...s,start:Math.max(s.start,other.end)}].filter(s=>s.start<s.end));
    }
    return spans;
  })}));
}

// Use source positions, not model output order or task titles. Context does not
// move a task ahead of the actual assigned requirement.
export function sourceRefComparator(source: Source, order?: string[]) {
  const passages=new Map(source.passages.map(p=>[p.id,p]));
  const positions=new Map((order||source.passages.map(p=>p.id)).map((id,i)=>[id,i]));
  return (a:Ref,b:Ref)=>(passages.get(a.passage_id)?.page??Infinity)-(passages.get(b.passage_id)?.page??Infinity)
    ||(positions.get(a.passage_id)??Infinity)-(positions.get(b.passage_id)??Infinity)||a.start-b.start;
}
export function firstTaskRef(task: ViewRequirement, compare: (a:Ref,b:Ref)=>number) {
  return [...(task.highlight_refs?.length?task.highlight_refs:task.refs)].sort(compare)[0];
}
export function taskSourceComparator(source:Source,order?:string[]) {
  const compare=sourceRefComparator(source,order);
  return (a:ViewRequirement,b:ViewRequirement)=>{const x=firstTaskRef(a,compare),y=firstTaskRef(b,compare);return x&&y?compare(x,y):x?-1:y?1:0;};
}
function PageImage({url,page}:{url:string;page:number}) {
  const [failed,setFailed]=useState(false),[attempt,setAttempt]=useState(0);
  return failed?<div className="index-page-error" role="alert">Page {page} could not load.<button onClick={()=>{setFailed(false);setAttempt(attempt+1);}}>Retry page {page}</button></div>
    :<img key={url+attempt} src={url} alt={`Original assignment page ${page}`} loading="lazy" onError={()=>setFailed(true)}/>;
}

export function SourceText({source,refs,order,onSource}:{source:Source;refs:Ref[];order?:string[];onSource:(ref:Ref)=>void}) {
  const passages=new Map(source.passages.map(p=>[p.id,p]));
  const groups=paragraphGroups(source,refs,order);
  return <div className="index-source-text">{groups.map((g,i)=>{
    const text=g.refs.map(ref=>quote(passages.get(ref.passage_id)!,ref)).join('\n');
    // Emphasize the instructor's original label, including its number and points.
    const lead=g.numbered?text.match(/^(?:\d+[a-z]?|\d+(?:\.\d+)+)[.)]\s+[^\n]*?(?:\(\d+\s*pts?\)\.|[.!?](?=\s))/i)?.[0]:undefined;
    return <section className={'index-passage'+(g.numbered?' index-numbered-instruction':'')} key={g.refs[0].passage_id+':'+g.refs[0].start}>
      <p>{lead?<><strong>{lead}</strong>{text.slice(lead.length)}</>:text}</p>
    </section>;
  })}</div>;
}

function FormattedExcerpts({source,refs,layout,pageUrl,onSource}:{source:Source;refs:Ref[];layout?:SourceLayout;pageUrl:(page:number)=>string;onSource:(ref:Ref)=>void}) {
 const byId=new Map(source.passages.map(p=>[p.id,p]));
 const pages=[...new Set(refs.map(r=>byId.get(r.passage_id)?.page).filter((n):n is number=>!!n))].sort((a,b)=>a-b);
 return <div className="index-formatted-excerpts">{pages.map(n=>{
   const owned=refs.filter(r=>byId.get(r.passage_id)?.page===n),ids=new Set(owned.map(r=>r.passage_id));
   // Preserve neighbouring columns in the original image; no cell text is inferred.
   for(const row of layout?.rows||[])if(row.page===n&&row.passage_ids.some(id=>ids.has(id)))row.passage_ids.forEach(id=>ids.add(id));
   const blocks=new Set([...ids].map(id=>byId.get(id)?.block));
   const ps=source.passages.filter(p=>p.page===n&&blocks.has(p.block));
   const page=source.pages[n-1],boxes=ps.map(p=>p.display_bbox).filter(b=>b.length===4);
   if(!boxes.length)return <SourceText key={n} source={source} refs={owned} order={layout?.passage_order} onSource={onSource}/>;
   const x=Math.max(0,Math.min(...boxes.map(b=>b[0]))-8),y=Math.max(0,Math.min(...boxes.map(b=>b[1]))-8),right=Math.min(page.width,Math.max(...boxes.map(b=>b[2]))+8),bottom=Math.min(page.height,Math.max(...boxes.map(b=>b[3]))+8);
   return <figure className="index-source-excerpt" key={n}><svg viewBox={`${x} ${y} ${right-x} ${bottom-y}`} role="img" aria-label={`Original source excerpt, page ${n}`}><title>{orderedRefs(source,owned,layout?.passage_order).map(ref=>quote(byId.get(ref.passage_id)!,ref)).join(' ')}</title><image href={pageUrl(n)} width={page.width} height={page.height}/></svg></figure>;
 })}</div>;
}

export function IndexWorkspace(props: Props) {
  const {name,source,members,requirements,dependencies,order,onEdit,onDownload,downloadBusy}=props;
  const [memberId,setMemberId]=useState(props.initialMemberId||members[0]?.id||'');
  const [selected,setSelected]=useState(props.focusedTaskId||''),[showShared,setShowShared]=useState(!!props.initialShared),[expanded,setExpanded]=useState(false);
  const [page,setPage]=useState(1),[zoom,setZoom]=useState('fit'),[navigation,setNavigation]=useState(0);
  const position=useRef<{page:number;ref?:Ref;offset?:number}>({page:1});
  const scroll=useRef<HTMLDivElement>(null),dialog=useRef<HTMLDialogElement>(null),expandButton=useRef<HTMLButtonElement>(null),mobilePdfButton=useRef<HTMLButtonElement>(null);
  const member=members.find(m=>m.id===memberId)||members[0];
  const compareRefs=useMemo(()=>sourceRefComparator(source,order),[source,order]);
  const sortTasks=useMemo(()=>taskSourceComparator(source,order),[source,order]);
  const tasks=useMemo(()=>requirements.filter(r=>r.category==='assignable'&&r.selected!==false&&(props.detailOnly&&props.focusedTaskId?r.id===props.focusedTaskId:r.owner===member?.id)).sort(sortTasks),[requirements,member?.id,sortTasks,props.detailOnly,props.focusedTaskId]);
  const shared=useMemo(()=>requirements.filter(r=>r.category==='shared').sort(sortTasks),[requirements,sortTasks]);
  const sharedRefs=useMemo(()=>orderedRefs(source,shared.flatMap(r=>r.refs),order),[source,shared,order]);
  const picked=tasks.find(r=>r.id===selected)||tasks[0];
  const presentation=useMemo(()=>picked?taskPresentation(source,picked,props.layout):null,[source,picked,props.layout]);
  const related=dependencies.filter(d=>d.target===picked?.id||d.source===picked?.id&&requirements.find(r=>r.id===d.target)?.owner!==member?.id);
  const refsFor=(r:ViewRequirement)=>{const view=taskPresentation(source,r,props.layout);return view.text.length?view.text:view.formatted.length?view.formatted:orderedRefs(source,r.refs,order);};
  const pageFor=(ref?:Ref)=>source.passages.find(p=>p.id===ref?.passage_id)?.page||1;
  const pagesFor=(r:Requirement)=>[...new Set(r.refs.map(ref=>pageFor(ref)))].sort((a,b)=>a-b);
  useEffect(()=>{if(!members.some(m=>m.id===memberId))setMemberId(members[0]?.id||'');},[members,memberId]);
  useEffect(()=>{const task=showShared?shared[0]:picked;if(task)jumpTo(pageFor(refsFor(task)[0]),refsFor(task)[0]);},[member?.id,picked?.id,props.revisionKey,showShared]);
  useEffect(()=>{
    if(!expanded)return;
    const el=dialog.current;if(!el)return;el.showModal();const previous=document.body.style.overflow;document.body.style.overflow='hidden';
    return()=>{el.close();document.body.style.overflow=previous;requestAnimationFrame(()=>{(matchMedia('(max-width: 760px)').matches?mobilePdfButton:expandButton).current?.focus();});};
  },[expanded]);
  // Scroll position is observed independently from navigation requests: reading
  // down the document must never trigger a jump back to the selected task.
  useLayoutEffect(()=>{
      const box=scroll.current;if(!box?.clientHeight)return;
      const dest=position.current;
      const sheet=box.querySelector<HTMLElement>(`[data-pdf-page="${dest.page}"]`);if(!sheet)return;
      const highlight=dest.ref?[...sheet.querySelectorAll<SVGElement>('[data-passage-id]')].find(el=>el.dataset.passageId===dest.ref!.passage_id&&Number(el.dataset.start)<=dest.ref!.start&&Number(el.dataset.end)>dest.ref!.start):undefined;
      const target=highlight||sheet;
      const top=box.scrollTop+target.getBoundingClientRect().top-box.getBoundingClientRect().top;
      box.scrollTo({top:Math.max(0,top+(highlight?-48:(dest.offset||0)*sheet.getBoundingClientRect().height)),behavior:'instant'});
  },[navigation,expanded,zoom]);
  function jumpTo(n:number,ref?:Ref){position.current={page:n,ref};setPage(n);setNavigation(v=>v+1);}
  function trackPage(){
    const box=scroll.current;if(!box?.clientHeight)return;
    const edge=box.getBoundingClientRect().top+24;
    const sheets=[...box.querySelectorAll<HTMLElement>('[data-pdf-page]')];
    const current=sheets.find(el=>el.getBoundingClientRect().bottom>edge)||sheets.at(-1);if(!current)return;
    const rect=current.getBoundingClientRect(),n=Number(current.dataset.pdfPage);
    position.current={page:n,offset:Math.max(0,(box.getBoundingClientRect().top-rect.top)/rect.height)};
    setPage(n);
  }
  function chooseMember(id:string){setMemberId(id);setSelected('');setShowShared(false);props.onMemberChange?.(id);}
  function chooseTask(id:string){setSelected(id);setShowShared(false);}
  function focusSource(ref:Ref){jumpTo(pageFor(ref),ref);setExpanded(true);}
  const switcher=<select aria-label="View another member" className="index-member-select" value={member?.id||''} onChange={e=>chooseMember(e.target.value)}>{members.map(m=><option key={m.id} value={m.id}>{m.name}</option>)}</select>;
  const memberName=member?.name||'Team';
  const visibleHighlights=showShared?shared:tasks;
  const evidenceOnly=!showShared&&picked?.highlight_refs?.length===0;
  const neutralHighlights=showShared||evidenceOnly;
  const segments=useMemo(()=>highlightSegments(evidenceOnly&&picked?[picked]:visibleHighlights,neutralHighlights),[visibleHighlights,neutralHighlights,evidenceOnly,picked]);
  const pdf=<section className={'index-pdf '+(expanded?'is-expanded':'')} aria-label="Highlighted original assignment" data-node-id="2:89">
    <div className="index-pdf-toolbar">
      <strong>Original assignment</strong>
      <div className="index-page-controls">
        <button aria-label="Previous page" disabled={page===1} onClick={()=>jumpTo(page-1)}><ChevronLeft size={17}/></button>
        <label><span className="sr-only">PDF page</span><select aria-label="PDF page" value={page} onChange={e=>jumpTo(+e.target.value)}>{source.pages.map(p=><option key={p.number} value={p.number}>{p.number}</option>)}</select><span> / {source.pages.length}</span></label>
        <button aria-label="Next page" disabled={page===source.pages.length} onClick={()=>jumpTo(page+1)}><ChevronRight size={17}/></button>
        {!expanded&&<button ref={expandButton} aria-label="Expand highlighted PDF" title="Expand highlighted PDF" onClick={()=>setExpanded(true)}><Maximize2 size={16}/></button>}
      </div>
    </div>
    {expanded&&<div className="index-pdf-options">{switcher}<select aria-label="PDF zoom" value={zoom} onChange={e=>setZoom(e.target.value)}><option value="fit">Fit width</option>{[75,100,125,150,200].map(n=><option key={n} value={n}>{n}%</option>)}</select><a href={props.sourceUrl} target="_blank" rel="noreferrer">{source.upload_kind==='image'?'Source image as PDF':'Unchanged original'} <ArrowUpRight size={14}/></a></div>}
    <div className="index-pdf-scroll member-pdf-scroll" ref={scroll} onScroll={trackPage} tabIndex={0} aria-label="Scrollable original PDF">
      {source.pages.map(info=><div key={info.number} data-pdf-page={info.number} className="index-pdf-page" style={{width:zoom==='fit'?'100%':info.width*Number(zoom)/100,aspectRatio:`${info.width}/${info.height}`}}>
        <PageImage key={props.pageUrl(info.number)} url={props.pageUrl(info.number)} page={info.number}/>
        <svg viewBox={`0 0 ${info.width} ${info.height}`} aria-label={`${showShared?'Shared instructions':memberName+"'s assigned source"} highlights`} className="index-highlights" data-node-id="2:95">
          {segments.map(({ref,tasks:owners},i)=>{
            const p=source.passages.find(p=>p.id===ref.passage_id);if(!p||p.page!==info.number)return null;
            const chars=p.source_kind==='visual'?p.chars.slice(0,1):p.chars.slice(ref.start,ref.end);if(!chars.length)return null;
            const focused=showShared||owners.some(r=>r.id===picked?.id),target=owners.find(r=>r.id===picked?.id)||owners[0];
            const label=`${showShared?'Everyone':memberName} · ${owners.map(r=>r.title||r.id).join(' / ')}`;
            return <g key={p.id+':'+i} role="button" tabIndex={0} aria-label={label} data-focused={focused} data-passage-id={p.id} data-start={ref.start} data-end={ref.end} onClick={()=>{if(!showShared)chooseTask(target.id);}} onKeyDown={e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();if(!showShared)chooseTask(target.id);}}}><title>{label}</title>{chars.map((c,j)=><polygon key={j} points={displayQuad(c.quad,info).map(p=>p.join(',')).join(' ')} fill={neutralHighlights?'#727D84':member?.color||'#35A087'} fillOpacity={focused?.28:.12}/>)}</g>;
          })}
        </svg>
      </div>)}
    </div>
    <div className="index-pdf-caption highlight-legend"><span className="index-dot" style={{background:neutralHighlights?'#727D84':member?.color}}/>{showShared?'Shared instructions':evidenceOnly?'Referenced instructions':memberName+'’s assigned passages'}</div>
  </section>;
  const taskIndex=tasks.findIndex(t=>t.id===picked?.id);
  return <section className={"index-workspace"+(props.compact?" index-review":"")+(props.detailOnly?' board-detail':'')}>
    {!props.detailOnly&&<header className="index-heading"><h1>{name}</h1><div className="index-heading-meta"><p>{memberName}’s workspace</p><DeadlineBadge value={props.deadline}/>{switcher}{onDownload&&member&&<button aria-label="Download highlighted PDF" disabled={downloadBusy} onClick={()=>onDownload(member)}><Download size={15}/><span>{downloadBusy?'Preparing…':'Download'}</span></button>}</div></header>}
    {!props.detailOnly&&<nav className="index-task-nav" aria-label="Member tasks">
      <div className="index-desktop-tasks">{!!shared.length&&<button className={showShared?'active':''} aria-current={showShared?'true':undefined} onClick={()=>setShowShared(true)}><span>01</span><span>Shared instructions</span></button>}{tasks.map((r,i)=><button key={r.id} className={picked?.id===r.id&&!showShared?'active':''} aria-current={picked?.id===r.id&&!showShared?'true':undefined} onClick={()=>chooseTask(r.id)}><span>{String(i+1+(shared.length?1:0)).padStart(2,'0')}</span><span>{r.title||'Task '+(i+1)}</span></button>)}</div>
      <label className="index-mobile-tasks"><span className="sr-only">Choose task</span><select aria-label="Choose task" value={showShared?'shared':picked?.id||''} onChange={e=>e.target.value==='shared'?setShowShared(true):chooseTask(e.target.value)}>{!!shared.length&&<option value="shared">01 · Shared instructions</option>}{tasks.map((r,i)=><option value={r.id} key={r.id}>{String(i+1+(shared.length?1:0)).padStart(2,'0')} / {String(tasks.length+(shared.length?1:0)).padStart(2,'0')} · {r.title||'Task '+(i+1)}</option>)}</select></label>
      <div className="index-nav-secondary">{members.filter(m=>m.id!==member?.id).map(m=><button key={m.id} onClick={()=>chooseMember(m.id)}>{m.name}’s tasks <ArrowUpRight size={14}/></button>)}</div>
    </nav>}
    <article className="index-task-detail" key={showShared?'shared':member?.id+'-'+picked?.id} data-node-id="2:81" aria-label={showShared?'Shared instructions':'Selected task'}>
      {showShared?<><span className="index-source-tag">FOR EVERYONE</span><h2>Shared instructions</h2>{shared.length?<><SourceText source={source} refs={sharedRefs.filter(ref=>!formattedPassageIds(source,props.layout).has(ref.passage_id))} order={order} onSource={focusSource}/><FormattedExcerpts source={source} refs={sharedRefs.filter(ref=>formattedPassageIds(source,props.layout).has(ref.passage_id))} layout={props.layout} pageUrl={props.pageUrl} onSource={focusSource}/></>:<p>No separate shared instructions were identified. The original assignment remains available.</p>}</>:picked?<>
        <div className="index-task-meta"><button className="index-source-tag" onClick={()=>focusSource(refsFor(picked)[0])}>SOURCE · {pagesFor(picked).length===1?'PAGE':'PAGES'} {pagesFor(picked).join(', ')} <ArrowUpRight size={12}/></button>{props.onReassign&&<label className="index-assign"><span>Assigned to</span><select aria-label="Assign task to" value={picked.owner||''} disabled={props.saving} onChange={e=>props.onReassign?.(picked,e.target.value)}>{members.map(m=><option key={m.id} value={m.id}>{m.name}</option>)}</select></label>}{onEdit&&<button className="index-edit" onClick={()=>onEdit(picked)}>Edit task</button>}</div>
        <h2>{picked.title||'Task '+(taskIndex+1)}</h2>
        <SourceText source={source} refs={presentation?.text||[]} order={order} onSource={focusSource}/>
        {!!presentation?.formatted.length&&<FormattedExcerpts source={source} refs={presentation.formatted} layout={props.layout} pageUrl={props.pageUrl} onSource={focusSource}/>}
        {!!related.length&&<section className="index-handoffs" aria-label="Team handoffs">{related.map((d,i)=>{const incoming=d.target===picked.id,other=requirements.find(r=>r.id===(incoming?d.source:d.target)),who=members.find(m=>m.id===other?.owner)?.name||'Unassigned teammate';if(incoming&&other?.owner===member?.id)return <p key={i}><strong>{d.blocking===false?'Optional reuse':'First complete'}</strong> · {other?.title||'Related task'}</p>;return <div key={i}><p><strong>{d.blocking===false?'Optional reuse':incoming?(d.kind==='inferred'?'May need':'Needs'):(d.kind==='inferred'?'Plan to share with':'Share with')}{d.blocking!==false&&!incoming?' '+who:''}</strong>{incoming?' '+(d.artifact||other?.title||'related work')+' from '+who:d.blocking===false?' · '+(d.artifact||other?.title||'related work'):' · '+(d.artifact||other?.title||'results')}</p></div>;})}</section>}
      </>:<div className="index-empty"><h2>No assigned tasks yet.</h2><p>{memberName} has no active tasks in this version.</p></div>}
    </article>
    <div className="index-inline-pdf">{!expanded&&pdf}</div>
    <div className="index-mobile-actions"><button ref={mobilePdfButton} className="primary" onClick={()=>setExpanded(true)}>View highlighted PDF <ArrowUpRight size={15}/></button>{showShared&&!!tasks.length&&<button onClick={()=>chooseTask(tasks[0].id)}>Next <ArrowRight size={15}/></button>}{!showShared&&taskIndex<tasks.length-1&&<button onClick={()=>chooseTask(tasks[taskIndex+1].id)}>Next <ArrowRight size={15}/></button>}</div>
    {expanded&&<dialog ref={dialog} className="index-pdf-dialog" aria-label="Expanded highlighted PDF" onCancel={e=>{e.preventDefault();setExpanded(false);}} onClick={e=>{if(e.target===e.currentTarget)setExpanded(false);}}><div className="index-dialog-heading"><button className="secondary" onClick={()=>setExpanded(false)}><ArrowLeft size={16}/> Back to {memberName}’s tasks</button><button aria-label="Close PDF" onClick={()=>setExpanded(false)}><X size={20}/></button></div>{pdf}</dialog>}
  </section>;
}
