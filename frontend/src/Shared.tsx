import {Brand} from './Brand';
import {useEffect,useState} from 'react';
import {ArrowUpRight} from 'lucide-react';
import {api} from './api';
import type {Member,Project,Dependency} from './types';
import {IndexWorkspace,ViewRequirement,DeadlineBadge} from './IndexWorkspace';
export {displayQuad} from './IndexWorkspace';
export type Layout={source_sha256:string;passage_order:string[];rows:{page:number;passage_ids:string[]}[];findings:{automatic_review?:{outcome:'clear'|'advisory'|'blocking';observation:string};id:string;page:number;severity:string;kind?:string;message:string;passage_ids:string[]}[];formatting:{page:number;message:string}[]};
type Published={expires_at?:string;project_deadline?:string|null;snapshot_id:string;latest_snapshot_id:string;revision_number:number;published_at:string;name:string;note:string;source:Project['source'];members:Member[];requirements:ViewRequirement[];dependencies:Dependency[];layout:Layout};
export function Shared({token}:{token:string}){
 const [data,setData]=useState<Published|null>(null),[memberId,setMemberId]=useState(''),[error,setError]=useState(''),[latest,setLatest]=useState(''),[downloadBusy,setDownloadBusy]=useState(false);
 async function load(){setError('');try{const d=await api<Published>('/shared/'+token);setData(d);setLatest(d.snapshot_id);setMemberId(id=>d.members.some(m=>m.id===id)?id:'');}catch(e){setError((e as Error).message);setData(null);}}
 useEffect(()=>{load();},[token]);
 useEffect(()=>{if(!data)return;let disposed=false;const timer=setInterval(()=>api<Published>('/shared/'+token+'/snapshots/'+data.snapshot_id).then(d=>{if(!disposed)setLatest(d.latest_snapshot_id);}).catch(e=>{if(!disposed){setError((e as Error).message);setData(null);}}),30000);return()=>{disposed=true;clearInterval(timer);};},[token,data?.snapshot_id]);
 const base=data?`/api/shared/${token}/snapshots/${data.snapshot_id}`:'';
 async function download(member:Member){setDownloadBusy(true);setError('');try{const r=await fetch(base+`/members/${member.id}/highlighted.pdf`);if(!r.ok)throw new Error('The published download is unavailable. The link may have been revoked.');const blob=await r.blob(),url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download=`${member.name}-highlighted-assignment.pdf`;a.click();setTimeout(()=>URL.revokeObjectURL(url),5000);}catch(e){setError((e as Error).message);}finally{setDownloadBusy(false);}}
 const nav=<header className="topbar index-topbar"><button className="brand" onClick={()=>setMemberId('')}><Brand/></button><span className="index-readonly">Shared workspace</span></header>;
 if(!data)return <div className="index-app">{nav}<main className="index-landing"><h1>{error?'This brief is unavailable.':'Opening your workspace…'}</h1>{error&&<p role="alert">{error}</p>}<button className="secondary" onClick={load}>Try again</button></main></div>;
 return <div className="index-app">{nav}{latest!==data.snapshot_id&&<div className="update-banner" role="status">A newer brief is available. <button onClick={load}>Load published update</button></div>}{error&&<p className="error" role="alert">{error}</p>}
 {!memberId?<main className="index-landing"><p>{data.name}</p><DeadlineBadge value={data.project_deadline}/><h1>Find your name.<br/>See your part.</h1><div className="index-member-grid">{data.members.map(m=><button className="index-member-choice" key={m.id} onClick={()=>setMemberId(m.id)}><span className="index-avatar" style={{background:m.color+'18',color:m.color}}>{m.name.slice(0,1)}</span><h2>{m.name}</h2><span>{data.requirements.filter(r=>r.category==='assignable'&&r.selected!==false&&r.owner===m.id).length} tasks</span><span>View brief <ArrowUpRight size={17}/></span></button>)}</div><p className="small-note">Anyone with this link can view each member’s tasks. {data.expires_at&&<>Available until {new Date(data.expires_at).toLocaleDateString()}.</>}</p></main>:<IndexWorkspace initialShared={data.requirements.some(r=>r.category==='shared')} deadline={data.project_deadline} key={data.snapshot_id} name={data.name} source={data.source} members={data.members} requirements={data.requirements} dependencies={data.dependencies} order={data.layout.passage_order} layout={data.layout} initialMemberId={memberId} onMemberChange={setMemberId} revisionKey={data.snapshot_id} pageUrl={page=>`${base}/pages/${page}.png`} sourceUrl={base+'/source.pdf'} onDownload={download} downloadBusy={downloadBusy}/>}
 {data.note&&<aside className="index-published-note">Organizer’s note: {data.note}</aside>}
 </div>;
}
