import {useEffect,useRef,useState,type ReactNode} from 'react';
import {Check,Minus,Plus} from 'lucide-react';
import {COLORS,type Member,type ProjectType} from './types';

export function FlowFrame({title,subtitle,intro,children,stage,onFileDrop,dropDisabled=false}:{title:ReactNode;subtitle?:string;intro?:ReactNode;children:ReactNode;stage:string;onFileDrop?:(file:File)=>void;dropDisabled?:boolean}){
 const heading=useRef<HTMLHeadingElement>(null);
 const dragDepth=useRef(0),[dragging,setDragging]=useState(false);
 useEffect(()=>{if(dropDisabled){dragDepth.current=0;setDragging(false);}},[dropDisabled]);
 useEffect(()=>{heading.current?.focus({preventScroll:true});window.scrollTo({top:0,behavior:'instant'});},[stage]);
 return <main className="flow-stage" key={stage} data-stage={stage}>
  <div className="flow-intro"><h1 ref={heading} tabIndex={-1}>{title}</h1>{subtitle&&<p>{subtitle}</p>}{intro}</div>
  <section className={`flow-card${onFileDrop?' flow-dropzone':''}${dragging?' is-dragging':''}`}
   onDragEnter={onFileDrop?e=>{if(!Array.from(e.dataTransfer.types).includes('Files'))return;e.preventDefault();if(!dropDisabled){dragDepth.current++;setDragging(true);}}:undefined}
   onDragOver={onFileDrop?e=>{if(!Array.from(e.dataTransfer.types).includes('Files'))return;e.preventDefault();e.dataTransfer.dropEffect=dropDisabled?'none':'copy';}:undefined}
   onDragLeave={onFileDrop?()=>{dragDepth.current=Math.max(0,dragDepth.current-1);if(!dragDepth.current)setDragging(false);}:undefined}
   onDrop={onFileDrop?e=>{e.preventDefault();dragDepth.current=0;setDragging(false);const file=e.dataTransfer.files[0];if(!dropDisabled&&file)onFileDrop(file);}:undefined}
  >{children}</section>
 </main>;
}

export function FileSummary({name}:{name:string}){return <div className="flow-file"><Check size={14}/><span>{name}</span></div>;}

export const PROJECT_TYPES: {id:ProjectType;name:string;description:string}[] = [
 {id:'academic',name:'Academic assignment',description:'Coursework, exercises and group projects.'},
 {id:'research',name:'Research & analysis',description:'Research questions, sources and experiments.'},
 {id:'shared_project',name:'Other shared project',description:'A shared brief with work to divide.'},
];

export function ProjectTypeSetup({value,description="",busy,onSubmit}:{value?:ProjectType|null;description?:string;busy:boolean;onSubmit:(type:ProjectType,description:string)=>void}){
 const [selected,setSelected]=useState<ProjectType>(value||'academic');
 const [context,setContext]=useState(description);
 return <form className="flow-type" onSubmit={e=>{e.preventDefault();if(!busy)onSubmit(selected,selected==='shared_project'?context.trim():'');}}>
  <p className="flow-kicker">02 / Project type</p>
  <h2>Choose what fits.</h2>
  <fieldset disabled={busy} className="flow-type-options"><legend className="sr-only">Project type</legend>
   {PROJECT_TYPES.map(type=><div key={type.id} className={`flow-type-option${selected===type.id?' selected':''}`}>
    <label className="flow-type-choice" htmlFor={`project-type-${type.id}`}><span className="flow-type-label">{type.name}</span>
    <input id={`project-type-${type.id}`} type="radio" name="project-type" value={type.id} checked={selected===type.id} onChange={()=>setSelected(type.id)} aria-label={type.name} aria-describedby={`type-${type.id}-description`}/>
    <span className="flow-type-description" id={`type-${type.id}-description`}>{type.description}</span></label>
    {type.id==='shared_project'&&selected===type.id&&<textarea className="flow-type-context" aria-label="Describe your project (optional)" placeholder="What’s the project about? (optional)" value={context} onChange={e=>setContext(e.target.value)} rows={3} maxLength={1000}/>}
   </div>)}
  </fieldset>
  <button className="primary flow-primary" type="submit" disabled={busy}>{busy?'Saving…':'Continue →'}</button>
  <p className="flow-type-next">Next: add your teammates</p>
 </form>;
}

export function equalShares(members:Member[]):Member[]{
 const hundredths=Math.floor(10000/members.length);
 return members.map((m,i)=>({...m,target:(i===members.length-1?10000-hundredths*(members.length-1):hundredths)/100}));
}

export function TeamSetup({members,deadline,busy,editing=false,onSubmit,onCancel,onBack}:{members:Member[];deadline?:string|null;busy:boolean;editing?:boolean;onSubmit:(members:Member[],deadline:string|null)=>void;onCancel?:()=>void;onBack?:(members:Member[],deadline:string|null)=>void}){
 const [draft,setDraft]=useState(()=>members.map(m=>({...m}))),[custom,setCustom]=useState(()=>members.some(m=>Math.abs(m.target-100/members.length)>.02)),[due,setDue]=useState(deadline||''),[showDue,setShowDue]=useState(!!deadline);
 const total=draft.reduce((n,m)=>n+m.target,0),valid=draft.every(m=>m.name.trim()&&Number.isFinite(m.target)&&m.target>=0&&m.target<=100)&&Math.abs(total-100)<.005;
 function resize(n:number){
  if(n<1||n>8)return;
  const next=Array.from({length:n},(_,i)=>draft[i]||{id:'member-'+crypto.randomUUID().slice(0,8),name:'',target:0,color:COLORS[i]});
  setDraft(custom?next:equalShares(next));
 }
 function update(i:number,patch:Partial<Member>){setDraft(draft.map((m,j)=>j===i?{...m,...patch}:m));}
 return <form className="flow-team" onSubmit={e=>{e.preventDefault();if(valid&&!busy)onSubmit(draft.map(m=>({...m,name:m.name.trim()})),due||null);}}>
  <p className="flow-kicker">03 / Your team</p>
  <fieldset disabled={busy}><legend className="sr-only">Team names and distribution</legend>
   <div className="flow-count"><label htmlFor="flow-count">Team members</label><div><button type="button" aria-label="Remove a member" disabled={draft.length===1} onClick={()=>resize(draft.length-1)}><Minus size={14}/></button><select id="flow-count" aria-label="Number of members" value={draft.length} onChange={e=>resize(+e.target.value)}>{Array.from({length:8},(_,i)=><option key={i} value={i+1}>{i+1}</option>)}</select><button type="button" aria-label="Add a member" disabled={draft.length===8} onClick={()=>resize(draft.length+1)}><Plus size={14}/></button></div></div>
   <div className="flow-names">{draft.map((m,i)=><label key={m.id}>Member {i+1}<input aria-label={`Member ${i+1} name`} value={m.name} placeholder="Name" required maxLength={80} onChange={e=>update(i,{name:e.target.value})}/></label>)}</div>
   <div className="flow-distribution"><span>{custom?'Custom effort targets':`Equal split · ${Number((100/draft.length).toFixed(1))}% each`}</span><button type="button" aria-expanded={custom} onClick={()=>{setCustom(!custom);if(custom)setDraft(equalShares(draft));}}>{custom?'Use equal shares':'Customize'}</button></div>
   {custom&&<div className="flow-optional"><p>Estimated effort, not a count of questions.</p>{draft.map((m,i)=><label key={m.id}>{m.name||`Member ${i+1}`}<input aria-label={`Member ${i+1} target`} type="number" min="0" max="100" step=".01" required value={m.target} onChange={e=>update(i,{target:e.target.valueAsNumber})}/><span>%</span></label>)}<p role="status">{Number.isFinite(total)?Number(total.toFixed(2)):0} / 100%{Math.abs(total-100)>=.005?' · Adjust the shares to total 100%.':''}</p></div>}
   <button className="flow-text" type="button" aria-expanded={showDue} onClick={()=>setShowDue(!showDue)}>{showDue?'Project deadline · optional':'+ Add a deadline'}</button>
   {showDue&&<div className="flow-optional"><input type="date" aria-label="Project deadline" value={due} onChange={e=>setDue(e.target.value)}/>{due&&<button className="flow-text" type="button" onClick={()=>setDue('')}>Remove deadline</button>}</div>}
  </fieldset>
  <button className="primary flow-primary" disabled={busy||!valid} type="submit">{busy?'Saving…':editing?'Save team & return':'Make our split →'}</button>
  {onBack&&<button className="flow-text" type="button" disabled={busy||!valid} onClick={()=>onBack(draft,due||null)}>← Project type</button>}
  {onCancel&&<button className="flow-text" type="button" disabled={busy} onClick={onCancel}>Cancel</button>}
 </form>;
}
