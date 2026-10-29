export type SavedProject={id:string;name:string;url:string;expires_at:string|null};
const key='organizer.private-projects.v1';
export function savedProjects():SavedProject[]{try{const all:SavedProject[]=JSON.parse(localStorage.getItem(key)||'[]');const live=all.filter(p=>p.expires_at&&Date.parse(p.expires_at)>Date.now());if(live.length!==all.length)localStorage.setItem(key,JSON.stringify(live));return live;}catch{return [];}}
export function rememberProject(p:SavedProject){try{localStorage.setItem(key,JSON.stringify([p,...savedProjects().filter(x=>x.id!==p.id)]));}catch{/* The URL remains available to copy when storage is disabled. */}}
export function forgetProject(id:string){try{localStorage.setItem(key,JSON.stringify(savedProjects().filter(p=>p.id!==id)));}catch{}}
export function managementParts(url=location.href){const hash=new URL(url,location.origin).hash;const m=hash.match(/^#\/manage\/([a-f0-9]{32})\/([A-Za-z0-9_-]+)$/);return m?{project_id:m[1],token:m[2]}:null;}
