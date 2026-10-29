import {useEffect,useState} from 'react';
import {api} from './api';
import type {Project,ProviderId,Job,Scores} from './types';
type Detail={deadline_seconds?:number;stage_deadline_seconds?:number;stage_started_epoch?:number;resume_available?:boolean;stages?:{stage:number;elapsed_seconds:number;usage?:{input_tokens?:number;output_tokens?:number}}[];provider?:{label:string;model:string};stream?:{received_characters:number;first_text_seconds?:number};operation?:string;base_revision?:number;elapsed_seconds?:number;checkpoint_id?:string;validation_errors?:string[];audit?:{summary:string;findings:{kind:string;message:string;package_ids:string[];passage_ids:string[]}[]}};
type CheckpointPlan={
 checkpointId:string;
 packages:Array<{id:string;title:string;scope:string;tasks:Array<{
  id:string;title:string;scores:Scores;criteria:Array<{text:string;passage_ids:string[]}>;
 }>}>;
};
const detail=(j:Job):Detail=>{try{return JSON.parse(j.details)}catch{return {}}};
export function JobPanel({project,busy,provider,action,refresh}:{project:Project;busy:boolean;provider:ProviderId;action:(fn:()=>Promise<void>)=>Promise<void>;refresh:()=>Promise<void>}){
 const [now,setNow]=useState(Date.now());
 const [savedPlan,setSavedPlan]=useState<CheckpointPlan|null>(null);
 const running=project.jobs.find(j=>j.status==='running');
 useEffect(()=>{if(!running)return;const t=setInterval(()=>setNow(Date.now()),1000);return()=>clearInterval(t)},[running?.id]);
 // A failed attempt against an older revision must not describe a newer saved draft.
 const latest=project.jobs.find(j=>{const base=detail(j).base_revision??j.base;return j.status!=='failed'||base===undefined||base>=project.current_revision});const info=latest?detail(latest):{};
 const generatedRevision=(info.base_revision??latest?.base??project.current_revision)+1;
 const editedSinceGeneration=latest?.status==='completed'&&['generate','repair','resume'].includes(info.operation||'generate')&&generatedRevision<project.current_revision;
 const stream=(running?detail(running):info).stream;
 const checkpoint=project.jobs.find(j=>j.status!=='completed'&&detail(j).checkpoint_id&&detail(j).base_revision===project.current_revision);
 const canRetry=!checkpoint&&latest?.status==='failed'&&info.base_revision===project.current_revision&&info.operation==='generate';
 const audit=project.jobs.find(j=>detail(j).audit);const auditInfo=audit?detail(audit):undefined;
 async function start(operation:string,checkpoint_id?:string){await action(async()=>{await api(`/projects/${project.id}/analysis`,{method:'POST',body:JSON.stringify({expected_revision:project.current_revision,provider,operation,checkpoint_id})});await refresh()})}
 return <section className="job-panel">
 {running?<div className="job-status"><strong>{running.stage}</strong><span>{Math.max(0,Math.floor((now-Date.parse(running.created||''))/1000))}s / {detail(running).deadline_seconds||120}s total{detail(running).stage_started_epoch?` · Stage ${Math.max(0,Math.floor(now/1000-detail(running).stage_started_epoch!))}s / ${detail(running).stage_deadline_seconds||120}s`:""}</span><button disabled={busy} onClick={()=>action(async()=>{await api(`/projects/${project.id}/jobs/${running.id}/cancel`,{method:'POST'});await refresh()})}>Cancel</button></div>:latest&&<div className={latest.error?'job-error':'job-result'}><strong>{latest.stage}</strong><span>{info.provider?.label} · {info.provider?.model} · {info.elapsed_seconds??Math.round((Date.parse(latest.updated||'')-Date.parse(latest.created||''))/1000)}s</span>{latest.error&&<p>{latest.error}</p>}</div>}
 {editedSinceGeneration&&<p className="generation-provenance">AI generation/check produced revision {generatedRevision}. Current revision {project.current_revision} includes later edits; those edits have not received a new AI check.</p>}
 {stream&&<p role="status">{stream.first_text_seconds===undefined?(running?'Waiting for the first response…':'No response text was received.'):`First text after ${stream.first_text_seconds}s · ${stream.received_characters.toLocaleString()} characters received`}{running&&stream.first_text_seconds!==undefined?' · Receiving the draft; total size is not known yet.':''}</p>}
 {info.stages?.length? <details className="job-timings"><summary>Request timings & usage</summary>{info.stages.map((s,i)=><small className="stage-usage" key={i}>Stage {s.stage}: {s.elapsed_seconds}s{s.usage?` · ${s.usage.input_tokens??0} input / ${s.usage.output_tokens??0} output tokens`:" · Token usage unavailable"}</small>)}</details>:null}
 <div className="job-actions">{canRetry&&<button className="primary" disabled={busy||!!running} onClick={()=>start('generate')}>Retry generation</button>}<button className="secondary" disabled={busy||!!running||!project.revision.requirements.some(r=>r.owner)} onClick={()=>start('audit')}>Check this draft</button>{checkpoint&&<button className="secondary" disabled={busy||!!running} onClick={()=>start(detail(checkpoint).resume_available?'resume':'repair',detail(checkpoint).checkpoint_id)}>{detail(checkpoint).resume_available?'Resume verification':'Repair draft'}</button>}</div>
 {checkpoint&&<button className="secondary" disabled={busy||!!running} onClick={()=>action(async()=>{const id=detail(checkpoint).checkpoint_id!;const cp=await api<{data:{plan?:{packages:NonNullable<typeof savedPlan>['packages']}}}>(`/projects/${project.id}/checkpoints/${id}`);setSavedPlan(cp.data.plan?{checkpointId:id,packages:cp.data.plan.packages}:null);})}>Inspect saved plan</button>}
 {savedPlan&&checkpoint&&savedPlan.checkpointId===detail(checkpoint).checkpoint_id&&<details className="checkpoint-preview" open><summary>Unverified checkpoint · not your saved proposal</summary><p>These tasks and scores have not passed the complete planning checks. No owners have been applied.</p>{savedPlan.packages.map(p=><details key={p.id}><summary>{p.title} · {p.scope} · {p.tasks.reduce((sum,t)=>sum+Object.values(t.scores).reduce((n,s)=>n+s.likely,0),0)} points</summary>{p.tasks.map(t=><section key={t.id}><strong>{t.title}</strong><ul>{t.criteria.map((c,i)=><li key={i}>{c.text} <small>Pages {[...new Set(c.passage_ids.map(id=>project.source.passages.find(p=>p.id===id)?.page))].join(', ')}</small></li>)}</ul></section>)}</details>)}</details>}
 {checkpoint&&<details className="draft-errors"><summary>Saved draft issues</summary><p>This checkpoint has not replaced your saved project.</p><ul>{(detail(checkpoint).validation_errors||[]).map((e,i)=><li key={i}>{e}</li>)}</ul></details>}
 {auditInfo?.audit&&<details className="audit-result" open><summary>AI check · revision {auditInfo.base_revision}{auditInfo.base_revision!==project.current_revision?' · Outdated':' · Current'}</summary><p>{auditInfo.audit.summary}</p><ul>{auditInfo.audit.findings.map((f,i)=><li key={i}><strong>{f.kind.replaceAll('_',' ')}</strong>: {f.message} <small>{[...f.package_ids,...f.passage_ids].join(', ')}</small></li>)}</ul><small>Advisory check; your division and approval are unchanged.</small></details>}
 </section>
}
