import type {Project,Ref,Requirement} from './types';
import {quote} from './types';
export type Source=Project['source'];
export type SourceLayout={formatted_passage_ids?:string[];passage_order:string[];rows?:{page:number;passage_ids:string[]}[]};
export type ReferencedTask=Requirement & {highlight_refs?:Ref[]};

export function normalizeRefs(refs:Ref[]):Ref[]{
 const groups=new Map<string,Ref[]>();for(const ref of refs){if(ref.end<=ref.start)continue;groups.set(ref.passage_id,[...(groups.get(ref.passage_id)||[]),{...ref}]);}
 return [...groups.values()].flatMap(group=>{const result:Ref[]=[];for(const ref of group.sort((a,b)=>a.start-b.start)){const last=result.at(-1);if(last&&ref.start<=last.end)last.end=Math.max(last.end,ref.end);else result.push(ref);}return result;});
}
export function subtractRefs(refs:Ref[],excluded:Ref[]):Ref[]{
 return normalizeRefs(refs.flatMap(ref=>{let spans=[ref];for(const other of excluded){if(other.passage_id!==ref.passage_id)continue;spans=spans.flatMap(s=>[{...s,end:Math.min(s.end,other.start)},{...s,start:Math.max(s.start,other.end)}].filter(s=>s.start<s.end));}return spans;}));
}
export function orderedRefs(source:Source,refs:Ref[],order?:string[]){
 const byId=new Map(source.passages.map(p=>[p.id,p]));const positions=new Map((order||source.passages.map(p=>p.id)).map((id,i)=>[id,i]));
 return normalizeRefs(refs).sort((a,b)=>(byId.get(a.passage_id)?.page??Infinity)-(byId.get(b.passage_id)?.page??Infinity)||(positions.get(a.passage_id)??Infinity)-(positions.get(b.passage_id)??Infinity)||a.start-b.start);
}
export const numberedInstruction=/^(?:\d+[a-z]?|\d+(?:\.\d+)+)[.)]\s+|^\([a-z0-9]+\)\s+|^[•●▪]\s+/i;
export function paragraphGroups(source:Source,refs:Ref[],order?:string[]){
 const byId=new Map(source.passages.map(p=>[p.id,p]));const positions=new Map((order||source.passages.map(p=>p.id)).map((id,i)=>[id,i]));
 const groups:{page:number;refs:Ref[];numbered:boolean}[]=[];
 for(const ref of orderedRefs(source,refs,order)){
  const p=byId.get(ref.passage_id);if(!p)continue;
  const numbered=numberedInstruction.test(quote(p,ref).trimStart()),last=groups.at(-1),previous=last?.refs.at(-1),prev=previous&&byId.get(previous.passage_id);
  const a=prev?.display_bbox||[],b=p.display_bbox||[];
  const adjacent=previous&&(positions.get(ref.passage_id)??-2)===(positions.get(previous.passage_id)??-4)+1;
  const continuous=prev&&a.length===4&&b.length===4&&Math.abs(b[0]-a[0])<Math.max(12,(source.pages[p.page-1]?.width||600)*.03)&&b[1]-a[3]>=-2&&b[1]-a[3]<=Math.max(8,(a[3]-a[1])*.85);
  // A block boundary is a PDF implementation detail. Join only adjacent,
  // geometrically continuous lines; never bridge omitted text or columns.
  if(last&&prev&&last.page===p.page&&!numbered&&adjacent&&(continuous||(a.length!==4&&prev.block===p.block)))last.refs.push(ref);
  else groups.push({page:p.page,refs:[ref],numbered});
 }
 return groups;
}
export function formattedPassageIds(source:Source,layout?:SourceLayout){
 const byId=new Map(source.passages.map(p=>[p.id,p]));const ids=new Set<string>(layout?.formatted_passage_ids||[]);
 for(const row of layout?.rows||[]){
  const cells=row.passage_ids.map(id=>byId.get(id)).filter(p=>!!p);
  if(cells.length<2)continue;
  const sorted=[...cells].sort((a,b)=>a.display_bbox[0]-b.display_bbox[0]);
  if(!sorted.some((p,i)=>i>0&&p.display_bbox[0]-sorted[i-1].display_bbox[2]>12))continue;
  for(const p of cells)ids.add(p.id);
 }
 // Include wrapped lines of the same cells, not just their first line.
 const blocks=new Set([...ids].map(id=>{const p=byId.get(id)!;return `${p.page}:${p.block}`;}));
 for(const p of source.passages)if(blocks.has(`${p.page}:${p.block}`))ids.add(p.id);
 for(const p of source.passages)if(p.unreliable||(p.source_kind&&p.source_kind!=='text'))ids.add(p.id);
 return ids;
}
export function taskPresentation(source:Source,task:ReferencedTask,layout?:SourceLayout){
 // Shared citations still explain integration tasks even when they are not owned highlights.
 const owned=orderedRefs(source,task.highlight_refs?.length?task.highlight_refs:task.refs,layout?.passage_order);
 const formatted=formattedPassageIds(source,layout);
 return {text:owned.filter(r=>!formatted.has(r.passage_id)),formatted:owned.filter(r=>formatted.has(r.passage_id)),
 context:orderedRefs(source,[...subtractRefs(task.refs,owned),...(task.context_refs||[])],layout?.passage_order)};
}
// Partition overlapping ranges so each character is painted once, retaining
// every task's association and exact code-point boundaries.
export function highlightSegments(tasks:ReferencedTask[],shared=false){
 const groups=new Map<string,{ref:Ref;task:ReferencedTask}[]>();
 for(const task of tasks)for(const ref of shared?task.refs:task.highlight_refs??task.refs)groups.set(ref.passage_id,[...(groups.get(ref.passage_id)||[]),{ref,task}]);
 return [...groups].flatMap(([passage_id,items])=>{
  const edges=[...new Set(items.flatMap(i=>[i.ref.start,i.ref.end]))].sort((a,b)=>a-b);
  return edges.slice(0,-1).flatMap((start,i)=>{const end=edges[i+1],owners=[...new Map(items.filter(x=>x.ref.start<=start&&x.ref.end>=end).map(x=>[x.task.id,x.task])).values()];return owners.length?[{ref:{passage_id,start,end},tasks:owners}]:[];});
 });
}
