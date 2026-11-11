import {useEffect,useMemo,useRef,useState,type CSSProperties,type ReactNode} from 'react';
import {ArrowLeft,ArrowUpRight,MoreHorizontal} from 'lucide-react';
import {DeadlineBadge,IndexWorkspace,firstTaskRef,sourceRefComparator,taskSourceComparator,withHighlightRefs} from './IndexWorkspace';
import {quote,type Project,type Requirement} from './types';
import './team-board.css';
import './board-motion.css';

type Props={project:Project;busy:boolean;onMove:(id:string,owner:string|null,locked:boolean)=>Promise<number>;onConfirm:()=>void;onReview:()=>void;confirmationNote?:ReactNode;acknowledged:boolean};
type Undo={id:string;owner:string|null;locked:boolean;revision:number;message:string};
const surfaces=['#e4ece3','#ebe7f1','#eee5da','#dfeaf0','#f0e2e7','#e8ecd8','#dcece6','#e9e5df'];

// Keep instructor labels; never substitute internal task IDs for numbering.
export function taskHeadline(task:Requirement,project:Pick<Project,'source'|'layout'>){
 const title=task.title?.trim()||'Assignment task';
 const match=title.match(/^((?:Part\s+[IVXLCDM\d]+|P\d+[a-z]?|\d+[a-z]?(?:\.\d+)*))(?:\s*[.:)–—-]\s*|\s+)(.+)$/i);
 if(match)return {label:match[1],title:match[2]};
 const ref=firstTaskRef(task,sourceRefComparator(project.source,project.layout?.passage_order));
 const passage=project.source.passages.find(p=>p.id===ref?.passage_id);
 const original=passage&&ref?quote(passage,ref).trim():'';
 const label=original.match(/^(Part\s+[IVXLCDM\d]+|P\d+[a-z]?|\d+[a-z]?(?:\.\d+)*)(?:[.):]|\s+[–—-])\s/i)?.[1];
 return {label:label|| (passage?`Page ${passage.page}`:'Task'),title};
}

export function TeamBoard({project,busy,onMove,onConfirm,onReview,confirmationNote,acknowledged}:Props){
 const [optimistic,setOptimistic]=useState<{id:string;owner:string|null;base:number}|null>(null);
 const requirements=useMemo(()=>withHighlightRefs(project.revision).map(r=>optimistic&&project.current_revision===optimistic.base&&r.id===optimistic.id?{...r,owner:optimistic.owner}:r),[project.revision,project.current_revision,optimistic]);
 useEffect(()=>{if(optimistic&&project.current_revision!==optimistic.base)setOptimistic(null);},[project.current_revision,optimistic]);
 const tasks=useMemo(()=>requirements.filter(r=>r.category==='assignable'&&r.selected!==false).sort(taskSourceComparator(project.source,project.layout?.passage_order)),[requirements,project.source,project.layout]);
 const members=project.revision.members;
 const unassigned=tasks.filter(t=>!members.some(m=>m.id===t.owner));
 const [detail,setDetail]=useState<string|null>(null),[menu,setMenu]=useState<string|null>(null),[drag,setDrag]=useState<string|null>(null),[over,setOver]=useState<string|null>(null);
 const [undo,setUndo]=useState<Undo|null>(null),[error,setError]=useState(''),[pending,setPending]=useState(false),[reveal,setReveal]=useState(true);
 const operation=useRef(false),menuRoot=useRef<HTMLDivElement>(null),heading=useRef<HTMLHeadingElement>(null),returnTo=useRef<string|null>(null);
 const saving=busy||pending;
 useEffect(()=>{const timer=setTimeout(()=>setReveal(false),2000);return()=>clearTimeout(timer);},[]);
 useEffect(()=>{if(undo&&project.current_revision>undo.revision)setUndo(null);},[project.current_revision,undo]);
 useEffect(()=>{if(!menu)return;function outside(e:PointerEvent){if(!menuRoot.current?.contains(e.target as Node))setMenu(null);}function escape(e:KeyboardEvent){if(e.key==='Escape'){setMenu(null);document.getElementById('task-menu-'+menu)?.focus();}}document.addEventListener('pointerdown',outside);document.addEventListener('keydown',escape);return()=>{document.removeEventListener('pointerdown',outside);document.removeEventListener('keydown',escape);};},[menu]);
 useEffect(()=>{if(detail){window.scrollTo({top:0,behavior:'instant'});heading.current?.focus({preventScroll:true});}},[detail]);
 async function move(task:Requirement,owner:string|null,restore?:Undo){
  if(operation.current||saving||(!restore&&task.owner===owner))return;
  operation.current=true;setPending(true);setOptimistic({id:task.id,owner,base:project.current_revision});setReveal(false);setError('');setMenu(null);setDrag(null);setOver(null);
  try{const revision=await onMove(task.id,owner,restore?restore.locked:!!owner);
   const name=members.find(m=>m.id===owner)?.name;
   setUndo(restore?null:{id:task.id,owner:task.owner,locked:!!task.owner_locked,revision,message:name?`${task.title||'Task'} moved to ${name}`:`${task.title||'Task'} is now unassigned`});
  }catch(e){setOptimistic(null);setError((e as Error).message||'The move could not be saved. Try again.');}
  finally{operation.current=false;setPending(false);}
 }
 function showDetail(id:string){returnTo.current=id;setMenu(null);setDetail(id);}
 function back(){setDetail(null);requestAnimationFrame(()=>document.getElementById(returnTo.current?.startsWith('board-shared-')?returnTo.current:'task-menu-'+returnTo.current)?.focus());}
 const selected=tasks.find(t=>t.id===detail);
 const selectedMember=members.find(m=>m.id===selected?.owner);
 const blockerCount=project.validation.length;
 function card(task:Requirement,index:number){
  const headline=taskHeadline(task,project);
  return <article key={task.id} className={`board-task ${index===0?'reveal-task-first':'reveal-task-next'}${drag===task.id?' is-dragging':''}${menu===task.id?' menu-open':''}`} data-task-id={task.id} aria-label={`${headline.label} · ${headline.title}`} draggable={!saving}
   onDragStart={e=>{if(saving){e.preventDefault();return;}e.dataTransfer.setData('application/x-organizer-task',task.id);e.dataTransfer.effectAllowed='move';setDrag(task.id);setMenu(null);setReveal(false);}}
   onDragEnd={()=>{setDrag(null);setOver(null);}}>
   <div className="board-task-copy"><span className="board-task-label">{headline.label}</span><h3>{headline.title}</h3></div>
   <div className="board-task-actions" ref={menu===task.id?menuRoot:undefined}>
    <button id={'task-menu-'+task.id} className="board-menu-trigger" aria-label={`Options for ${task.title||headline.title}`} aria-expanded={menu===task.id} disabled={saving} onClick={()=>{setReveal(false);setMenu(menu===task.id?null:task.id);}}><MoreHorizontal size={20}/></button>
    {menu===task.id&&<div className="board-menu" role="group" aria-label="Task options">
     <button onClick={()=>showDetail(task.id)}>View instructions <ArrowUpRight size={15}/></button>
     <label>Move to<select aria-label={`Move ${task.title||headline.title} to`} value={task.owner||''} onChange={e=>void move(task,e.target.value||null)}><option value="" disabled>Choose a member</option>{members.map(m=><option key={m.id} value={m.id} disabled={m.target<=0}>{m.name}</option>)}</select></label>
     {task.owner&&<button className="board-unassign" onClick={()=>void move(task,null)}>Unassign task</button>}
    </div>}
   </div>
  </article>;
 }
 return <main className="team-board" data-reveal={reveal&&!detail} aria-busy={saving}>
  {error&&<p className="board-error" role="alert">{error}</p>}
  {pending&&<span className="sr-only" role="status">Saving move…</span>}
  {detail?<>
   <div className="board-detail-nav"><button onClick={back}><ArrowLeft size={16}/> Back to the split</button><div><button className="board-advanced" onClick={onReview}>Edit allocation</button><span>{detail==='shared'?'Everyone':selectedMember?.name||'Unassigned'}</span></div></div>
   <h1 className="sr-only" ref={heading} tabIndex={-1}>{detail==='shared'?'Shared instructions':selected?.title||'Task instructions'}</h1>
   <IndexWorkspace key={detail} detailOnly focusedTaskId={selected?.id} initialShared={detail==='shared'} initialMemberId={selected&&!selected.owner?'unassigned':selectedMember?.id} deadline={project.revision.project_deadline} name={project.name} source={project.source} members={selected&&!selected.owner?[...members,{id:'unassigned',name:'Unassigned',target:0,color:'#727D84'}]:members} requirements={requirements.map(r=>selected&&!selected.owner&&r.id===selected.id?{...r,owner:'unassigned'}:r)} dependencies={project.revision.dependencies} layout={project.layout} order={project.layout?.passage_order} revisionKey={project.id+':'+project.current_revision} pageUrl={n=>`/api/projects/${project.id}/pages/${n}.png`} sourceUrl={`/api/projects/${project.id}/source.pdf`}/>
  </>:<>
   <header className="board-intro"><p>{project.name}</p><h1>Your team. Your split.</h1><div><p className="board-desktop-hint">Drag a task to another person. Open ••• for instructions.</p><p className="board-touch-hint">Open ••• to view instructions or move a task.</p><DeadlineBadge value={project.revision.project_deadline}/></div></header>
   <div className="member-board" style={{'--member-count':Math.min(members.length,4)} as CSSProperties} aria-label="Team allocation">
    {members.map((member,i)=>{const owned=tasks.filter(t=>t.owner===member.id),work=optimistic?{estimated:100*owned.reduce((n,t)=>n+t.effort,0)/(tasks.reduce((n,t)=>n+t.effort,0)||1)}:project.metrics.workloads.find(w=>w.member_id===member.id);return <section key={member.id} data-member-id={member.id} aria-label={`${member.name}’s tasks`} className={`board-member ${i<(members.length-1)/2?'reveal-left':i>(members.length-1)/2?'reveal-right':'reveal-center'}${over===member.id?' is-drop-target':''}`} style={{'--member-surface':surfaces[i%surfaces.length]} as CSSProperties}
     onDragOver={e=>{if(!saving&&drag&&member.target>0){e.preventDefault();e.dataTransfer.dropEffect='move';setOver(member.id);}}} onDragLeave={e=>{if(!e.currentTarget.contains(e.relatedTarget as Node))setOver(null);}}
     onDrop={e=>{e.preventDefault();const id=e.dataTransfer.getData('application/x-organizer-task');const task=tasks.find(t=>t.id===id);if(task&&id===drag&&member.target>0)void move(task,member.id);setDrag(null);setOver(null);}}>
     <header><div><h2><i aria-hidden="true" style={{background:member.color}}/>{member.name}</h2><span>{owned.length} {owned.length===1?'task':'tasks'}</span></div><p title={`Requested share: ${member.target}%`}>{work?`About ${Math.round(work.estimated)}% of the work`:`${member.target}% target`}</p></header>
     <div className="board-task-list">{requirements.some(r=>r.category==='shared')&&<button id={'board-shared-'+member.id} className="board-shared-card" onClick={()=>{returnTo.current='board-shared-'+member.id;setDetail('shared');}}><span>Read first · Everyone</span><strong>Shared instructions</strong></button>}{owned.map(card)}</div>{!owned.length&&<p className="board-empty">Drop a task here, or use its ••• menu.</p>}
    </section>;})}
   </div>
   {!!unassigned.length&&<section className="board-unassigned-tray" aria-label="Unassigned tasks"><h2>{unassigned.length} unassigned</h2><p>Choose an owner before sharing.</p><div>{unassigned.map(card)}</div></section>}
   {undo&&<div className="board-toast" role="status"><span>{undo.message}</span><button disabled={saving} onClick={()=>{const task=tasks.find(t=>t.id===undo.id);if(task)void move(task,undo.owner,undo);}}>Undo</button><button aria-label="Dismiss update" onClick={()=>setUndo(null)}>×</button></div>}
   <footer className="board-footer"><div>{!!blockerCount&&<button className="board-review-needed" onClick={onReview}>Review needed · {blockerCount}</button>}{confirmationNote}</div><button className="primary" disabled={saving||!!unassigned.length||!!blockerCount||!acknowledged} onClick={onConfirm}>{saving?'Saving…':project.approved_revision===project.current_revision?'Share with team':'Confirm split →'}</button></footer>
  </>}
 </main>;
}
