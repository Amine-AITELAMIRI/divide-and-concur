import {describe,it,expect} from 'vitest';
import {paragraphGroups,taskPresentation,highlightSegments,normalizeRefs,type Source,type ReferencedTask} from './sourcePresentation';
import {quote,type Ref} from './types';
const line=(id:string,text:string,page:number,block:number,x:number,y:number,width=450)=>({id,text,page,block,order:0,analysis_text:text,bbox:[x,y,x+width,y+14],display_bbox:[x,y,x+width,y+14],chars:[],words:[],unreliable:false});
const ps=[line('table1','California',1,1,50,50,60),line('table2','Regression',1,2,150,50,70),line('intro','Background.',2,3,50,50),line('a','4a. AdaBoost (10 pts). Use SAMME',2,4,50,80),line('a2','with depth 1, 2, 4 and 8.',2,4,50,98),line('a3',"Answer: does validation error fall?",2,5,53,116),line('b','4b. Sample weights (5 pts). Show 20 images.',2,6,50,145),line('other','An unassigned instruction.',2,7,50,163),line('b2','Do not join across omitted instructions.',2,8,50,181)];
const source={sha256:'fixture',warnings:[],pages:[1,2].map(number=>({number,width:600,height:800,rotation:0,cropbox:[],warnings:[]})),passages:ps} as Source;
const ref=(id:string,start=0,end?:number):Ref=>({passage_id:id,start,end:end??Array.from(ps.find(p=>p.id===id)!.text).length});
const layout={passage_order:ps.map(p=>p.id),rows:[{page:1,passage_ids:['table1','table2']}]};
const task=(refs:Ref[],highlight_refs?:Ref[])=>({id:'t',refs,highlight_refs,context_refs:[],category:'assignable'} as unknown as ReferencedTask);
describe('source-faithful presentation',()=>{
 it('reassembles complete numbered instructions across PDF blocks without dropping source characters',()=>{
  const refs=['a','a2','a3','b'].map(id=>ref(id));const groups=paragraphGroups(source,refs,layout.passage_order);
  expect(groups.map(g=>g.refs.map(r=>r.passage_id))).toEqual([['a','a2','a3'],['b']]);expect(groups.map(g=>g.numbered)).toEqual([true,true]);
  expect(groups.flatMap(g=>g.refs).map(r=>quote(ps.find(p=>p.id===r.passage_id)!,r))).toEqual(refs.map(r=>quote(ps.find(p=>p.id===r.passage_id)!,r)));
 });
 it('does not join through omitted lines, columns or page boundaries',()=>{
  expect(paragraphGroups(source,['table1','table2','b','b2'].map(id=>ref(id)),layout.passage_order)).toHaveLength(4);
 });
 it('separates formatted cells and classified context without changing assigned ranges',()=>{
  const r=task(['table1','intro','a','a2','a3','b'].map(id=>ref(id)),['table1','a','a2','a3','b'].map(id=>ref(id)));const view=taskPresentation(source,r,layout);
  expect(view.text.map(r=>r.passage_id)).toEqual(['a','a2','a3','b']);expect(view.formatted).toEqual([ref('table1')]);expect(view.context).toEqual([ref('intro')]);
  expect(normalizeRefs([...view.text,...view.formatted]).sort((a,b)=>a.passage_id.localeCompare(b.passage_id))).toEqual(normalizeRefs(r.highlight_refs!).sort((a,b)=>a.passage_id.localeCompare(b.passage_id)));
 });
 it('paints overlapping assigned ranges once and keeps exact repeated-text and Unicode offsets',()=>{
  const a={...task([ref('a',0,8)]),id:'A'},b={...task([ref('a',4,12),ref('b',0,8)]),id:'B'};
  const segments=highlightSegments([a,b]);expect(segments.map(s=>[s.ref.passage_id,s.ref.start,s.ref.end,s.tasks.map(t=>t.id)])).toEqual([['a',0,4,['A']],['a',4,8,['A','B']],['a',8,12,['B']],['b',0,8,['B']]]);
  const chars=segments.flatMap(s=>Array.from({length:s.ref.end-s.ref.start},(_,i)=>`${s.ref.passage_id}:${i+s.ref.start}`));expect(new Set(chars).size).toBe(chars.length);
  expect(highlightSegments([task([ref('a')],[])])).toEqual([]);
  const unicode={...ps[0],text:'A😀B😀C'};expect(quote(unicode,{passage_id:unicode.id,start:3,end:4})).toBe('😀');
 });
});
