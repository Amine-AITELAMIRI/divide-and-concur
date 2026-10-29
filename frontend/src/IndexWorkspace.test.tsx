import {describe,it,expect,vi,beforeEach,afterEach} from 'vitest';
import {render,screen,fireEvent,cleanup} from '@testing-library/react';
import {IndexWorkspace,SourceText,withHighlightRefs} from './IndexWorkspace';
import type {Project,Requirement,Revision} from './types';
const ref=(id:string,start=0,end=12)=>({passage_id:id,start,end});
const source={sha256:'source',warnings:[],pages:[1,2].map(number=>({number,width:600,height:800,rotation:0,cropbox:[],warnings:[]})),passages:[1,2].map(n=>({id:'p'+n,page:n,block:0,order:n,text:n===1?'Exact task A':'Exact task B',analysis_text:'',bbox:[],display_bbox:[],words:[],unreliable:false,chars:Array.from('Exact task A').map((text,i)=>({id:String(i),text,bbox:[i*5,10,i*5+5,20],quad:[[i*5,10],[i*5+5,10],[i*5,20],[i*5+5,20]]}))}))} as Project['source'];
const members=[{id:'m1',name:'Amine',target:50,color:'#276751'},{id:'m2',name:'Maya',target:50,color:'#6254cc'}];
const task=(id:string,owner:string,passage:string)=>({id,title:id,owner,category:'assignable',selected:true,refs:[ref(passage)],context_refs:[],effort:1,needs_review:false,inseparable:false,rationale:'',description:'GENERATED TEXT IS NOT SOURCE'} as Requirement);
beforeEach(()=>{HTMLElement.prototype.scrollTo=vi.fn();window.matchMedia=vi.fn().mockReturnValue({matches:false});HTMLDialogElement.prototype.showModal=function(){this.setAttribute('open','');};HTMLDialogElement.prototype.close=function(){this.removeAttribute('open');};});
afterEach(cleanup);
describe('Index reading workspace',()=>{
 it('shows source text only and switches task, owner and PDF together',()=>{
  render(<IndexWorkspace name="Assignment" source={source} members={members} requirements={[task('Task A','m1','p1'),task('Task B','m2','p2')]} dependencies={[]} revisionKey="1" sourceUrl="/original.pdf" pageUrl={n=>`/page/${n}.png`}/>);
  expect(screen.getByText('Exact task A')).toBeVisible();expect(screen.queryByText('GENERATED TEXT IS NOT SOURCE')).toBeNull();
  expect(screen.getAllByRole('img')).toHaveLength(2);expect(screen.getByLabelText('PDF page')).toHaveValue('1');
  fireEvent.change(screen.getByLabelText('View another member'),{target:{value:'m2'}});
  expect(screen.getByText('Exact task B')).toBeVisible();expect(screen.queryByText('Exact task A')).toBeNull();expect(screen.getByLabelText('PDF page')).toHaveValue('2');
  fireEvent.click(screen.getByRole('button',{name:'Expand highlighted PDF'}));expect(screen.getByRole('dialog')).toHaveAttribute('open');
  fireEvent.click(screen.getByRole('button',{name:'Close PDF'}));expect(screen.queryByRole('dialog')).toBeNull();expect(document.body.style.overflow).toBe('');
 });
 it('orders shuffled tasks by their earliest owned passage and character position',()=>{
  const requirements=[{...task('Last','m1','p2'),refs:[ref('p1'),ref('p2')],highlight_refs:[ref('p2')]},{...task('Middle','m1','p1'),refs:[ref('p1',7,12)]},{...task('First','m1','p2'),refs:[ref('p2'),ref('p1',2,6)]}];
  render(<IndexWorkspace name="Assignment" source={source} members={members} requirements={requirements} dependencies={[]} revisionKey="1" sourceUrl="/original.pdf" pageUrl={n=>`/page/${n}.png`}/>);
  expect([...document.querySelectorAll('.index-desktop-tasks button')].map(el=>el.textContent)).toEqual(['01First','02Middle','03Last']);
  expect([...screen.getByLabelText('Choose task').querySelectorAll('option')].map(el=>el.value)).toEqual(['First','Middle','Last']);
  expect(requirements.map(r=>r.id)).toEqual(['Last','Middle','First']);
 });
 it('keeps all PDF pages mounted and retries a failed page independently',()=>{
  render(<IndexWorkspace name="Assignment" source={source} members={members} requirements={[task('First','m1','p1')]} dependencies={[]} revisionKey="1" sourceUrl="/original.pdf" pageUrl={n=>`/page/${n}.png`}/>);
  const first=screen.getByRole('img',{name:'Original assignment page 1'});
  fireEvent.error(screen.getByRole('img',{name:'Original assignment page 2'}));
  expect(screen.getByRole('alert')).toHaveTextContent('Page 2 could not load.');expect(first).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button',{name:'Retry page 2'}));expect(screen.getAllByRole('img')).toHaveLength(2);
  fireEvent.change(screen.getByLabelText('PDF page'),{target:{value:'2'}});expect(first).toBeInTheDocument();
 });
 it('keeps shared instructions accessible and omits unselected optional work',()=>{
  render(<IndexWorkspace name="Assignment" source={source} members={members} requirements={[{...task('Optional','m1','p1'),scope:'optional',selected:false},{...task('Rules','m1','p2'),category:'shared',owner:null}]} dependencies={[]} revisionKey="1" sourceUrl="/original.pdf" pageUrl={n=>`/page/${n}.png`}/>);
  expect(screen.getByText('No assigned tasks yet.')).toBeVisible();expect(screen.queryByRole('button',{name:/Optional/})).toBeNull();fireEvent.click(screen.getByRole('button',{name:'01 Shared instructions'}));expect(screen.getByText('Exact task B')).toBeVisible();
 });
 it('sorts source slices by document order and retains Unicode characters',()=>{
  const fixture={...source,passages:[{...source.passages[0],text:'A😀BC'},{...source.passages[1],text:'Second'}]};
  render(<SourceText source={fixture} refs={[ref('p2',0,6),ref('p1',1,3)]} order={['p1','p2']} onSource={()=>{}}/>);
  const quotes=document.querySelectorAll('.index-passage p');expect([...quotes].map(p=>p.textContent)).toEqual(['😀B','Second']);
 });
 it('excludes shared/context ranges from owned highlights like PDF exports',()=>{
  const revision={format_version:3,requirements:[{...task('Task','m1','p1'),refs:[ref('p1',0,12)]}],classifications:[{category:'context',refs:[ref('p1',0,3)]},{category:'shared',refs:[ref('p1',7,9)]}]} as unknown as Revision;
  expect(withHighlightRefs(revision)[0].highlight_refs).toEqual([ref('p1',3,7),ref('p1',9,12)]);
 });
});

describe('minimal team controls and visual sources',()=>{
 it('shows one project date and lets the organizer reassign without editing source text',()=>{
  const reassign=vi.fn();
  render(<IndexWorkspace name="Assignment" source={source} members={members} requirements={[task('Task A','m1','p1')]} dependencies={[]} revisionKey="1" sourceUrl="/original.pdf" pageUrl={n=>`/page/${n}.png`} deadline="2026-11-20" onReassign={reassign}/>);
  expect(screen.getByText('Due Nov 20, 2026')).toHaveAttribute('datetime','2026-11-20');
  fireEvent.change(screen.getByLabelText('Assign task to'),{target:{value:'m2'}});
  expect(reassign).toHaveBeenCalledWith(expect.objectContaining({id:'Task A'}),'m2');
  expect(screen.getByText('Exact task A')).toBeVisible();
 });
 it('names handoff partners and labels inferred dependencies',()=>{
  render(<IndexWorkspace name="Assignment" source={source} members={members} requirements={[task('Task A','m1','p1'),task('Task B','m2','p2')]} dependencies={[{source:'Task B',target:'Task A',kind:'inferred',artifact:'cleaned dataset',explanation:'The analysis needs cleaned inputs.',blocking:true} as any]} revisionKey="1" sourceUrl="/original.pdf" pageUrl={n=>`/page/${n}.png`}/>);
  expect(screen.getByLabelText('Team handoffs')).toHaveTextContent('May need cleaned dataset from Maya');
  expect(screen.queryByText('Suggested handoff')).toBeNull();
  expect(screen.queryByText('Assignment context')).toBeNull();
  expect(screen.queryByLabelText('Assign task to')).toBeNull();
 });
 it('renders scan evidence as original excerpts and paints visual anchors only once',()=>{
  const fixture={...source,passages:[{...source.passages[0],source_kind:'ocr' as const,display_bbox:[30,40,300,70],text:'WRONG OCR MUST NOT BE A QUOTE'},{...source.passages[1],page:1,source_kind:'visual' as const,display_bbox:[30,100,300,250],text:'[Visual region]'}]};
  render(<IndexWorkspace name="Scan" source={fixture} members={members} requirements={[{...task('Task A','m1','p1'),refs:[ref('p1'),ref('p2')]}]} dependencies={[]} revisionKey="1" sourceUrl="/original.pdf" pageUrl={n=>`/page/${n}.png`}/>);
  expect(screen.getByRole('img',{name:'Original source excerpt, page 1'})).toBeVisible();
  expect(document.querySelectorAll('.index-source-text p')).toHaveLength(0);
  expect(document.querySelectorAll('[data-passage-id="p2"] polygon')).toHaveLength(1);
 });
});

it('puts shared instructions first without page headings or repeated source links',()=>{
 const rules={...task('Source page 1','m1','p2'),category:'shared' as const,owner:null};
 render(<IndexWorkspace initialShared name="Assignment" source={source} members={members} requirements={[task('Task A','m1','p1'),rules]} dependencies={[]} revisionKey="1" sourceUrl="/original.pdf" pageUrl={n=>`/page/${n}.png`}/>);
 expect([...document.querySelectorAll('.index-desktop-tasks button')].map(el=>el.textContent)).toEqual(['01Shared instructions','02Task A']);
 expect(screen.getByLabelText('Choose task')).toHaveValue('shared');
 expect(screen.getByText('Exact task B')).toBeVisible();
 expect(screen.queryByRole('heading',{name:'Source page 1'})).toBeNull();
 expect(screen.queryByRole('button',{name:/View source passage/})).toBeNull();
});
it('shows source citations for integration work even when all highlights are shared',()=>{
 const integration={...task('Submit the work','m1','p1'),highlight_refs:[]};
 render(<IndexWorkspace name="Assignment" source={source} members={members} requirements={[integration]} dependencies={[]} revisionKey="1" sourceUrl="/original.pdf" pageUrl={n=>`/page/${n}.png`}/>);
 expect(screen.getByText('Exact task A')).toBeVisible();
 expect(screen.getByText('Referenced instructions')).toBeVisible();
 expect(document.querySelector('polygon')).toHaveAttribute('fill','#727D84');
 expect(integration.highlight_refs).toEqual([]);
});
