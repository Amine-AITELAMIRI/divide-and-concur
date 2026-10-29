import {useState} from 'react';
import type {Project} from './types';
import {api} from './api';
import {savedProjects,rememberProject,forgetProject} from './management';
export function ProjectAccess({project,onDelete,onExpiry,embedded=false}:{project:Project;embedded?:boolean;onDelete:()=>void;onExpiry:(value:string)=>void}){
 const [busy,setBusy]=useState(false),[confirm,setConfirm]=useState(false),[error,setError]=useState(''),[copied,setCopied]=useState(false);
 const url=savedProjects().find(p=>p.id===project.id)?.url||location.href;
 const date=project.expires_at?new Date(project.expires_at).toLocaleDateString(undefined,{month:'short',day:'numeric',year:'numeric'}):'';
 async function extend(){setBusy(true);setError('');try{const r=await api<{expires_at:string}>(`/projects/${project.id}/extend`,{method:'POST'});rememberProject({id:project.id,name:project.name,url,expires_at:r.expires_at});onExpiry(r.expires_at);}catch(e){setError((e as Error).message);}finally{setBusy(false);}}
 async function remove(){setBusy(true);setError('');try{await api(`/projects/${project.id}`,{method:'DELETE'});forgetProject(project.id);onDelete();}catch(e){setError((e as Error).message);}finally{setBusy(false);}}
 const content=<div><p>Keep this link to edit or delete your project. Share the public link with your team.</p><label>Private management link<input readOnly value={new URL(url,location.origin).href} onFocus={e=>e.target.select()}/></label><div className="project-access-actions"><button disabled={busy} onClick={async()=>{try{await navigator.clipboard.writeText(new URL(url,location.origin).href);setCopied(true);}catch{setError('Select and copy the private link above.');}}}>{copied?'Copied':'Copy private link'}</button><button disabled={busy} onClick={extend}>Keep for another 30 days</button><button disabled={busy} className="text-button" onClick={()=>setConfirm(true)}>Delete project</button></div><p className="small-note">Both links expire on {date}. Uploaded files, drafts and exports are then deleted.</p>{confirm&&<div role="alert"><p>Delete this project and all its files now? Both links will stop working. This cannot be undone.</p><button disabled={busy} onClick={remove}>Delete permanently</button><button disabled={busy} onClick={()=>setConfirm(false)}>Cancel</button></div>}{error&&<p role="alert">{error}</p>}</div>;
 return embedded?<section className="project-access-embedded">{content}</section>:<details className="project-access"><summary>Private link & expiry <span>· Deletes {date}</span></summary>{content}</details>;
}
