import {afterEach,beforeEach,describe,expect,it,vi} from 'vitest';
import {act,cleanup,fireEvent,render,screen,waitFor,within} from '@testing-library/react';
import {TeamBoard,taskHeadline} from './TeamBoard';
import type {Project,Requirement} from './types';
const task=(id:string,owner:string|null,page:number):Requirement=>({id,title:id==='a'?'4a. AdaBoost':'4b. Sample weights',owner,owner_locked:false,category:'assignable',refs:[{passage_id:'p'+page,start:0,end:19}],context_refs:[],effort:1,rationale:'',inseparable:false,needs_review:false});
const project={created:'2026-11-10',id:'p',name:'Assignment',current_revision:3,approved_revision:null,source:{sha256:'s',warnings:[],pages:[1,2].map(number=>({number,width:600,height:800,rotation:0,cropbox:[],warnings:[]})),passages:[1,2].map(n=>({id:'p'+n,page:n,block:0,order:n,text:'Exact instruction '+n,analysis_text:'',bbox:[],display_bbox:[],words:[],chars:[],unreliable:false}))},revision:{members:[{id:'m1',name:'Amine',target:50,color:'#256B57'},{id:'m2',name:'Maya',target:50,color:'#6254cc'}],requirements:[task('b','m1',2),task('a','m1',1)],dependencies:[],notes:[],extraction_acknowledged:true},metrics:{workloads:[{member_id:'m1',target:50,estimated:100,count:2},{member_id:'m2',target:50,estimated:0,count:0}],handoffs:[],unassigned:[],unresolved:[],compromises:[]},jobs:[],history:[],validation:[]} as Project;
const props={project,busy:false,onMove:vi.fn().mockResolvedValue(4),onConfirm:vi.fn(),onReview:vi.fn(),acknowledged:true};
beforeEach(()=>{vi.clearAllMocks();window.scrollTo=vi.fn();HTMLElement.prototype.scrollTo=vi.fn();window.matchMedia=vi.fn().mockReturnValue({matches:false});});afterEach(cleanup);
describe('B member board',()=>{
 it('keeps instructor numbering and document order; details remain on demand',()=>{
  render(<TeamBoard {...props}/>);
  const column=screen.getByRole('region',{name:'Amine’s tasks'});
  expect(within(column).getAllByRole('article').map(el=>el.getAttribute('data-task-id'))).toEqual(['a','b']);
  expect(within(column).getByText('4a')).toBeVisible();expect(screen.queryByText('Exact instruction 1')).toBeNull();
  fireEvent.click(screen.getByRole('button',{name:'Options for 4a. AdaBoost'}));fireEvent.click(screen.getByRole('button',{name:'View instructions'}));
  expect(screen.getByText('Exact instruction 1')).toBeVisible();expect(screen.queryByText('Exact instruction 2')).toBeNull();
  expect(screen.getAllByRole('img')).toHaveLength(2);expect(screen.queryByLabelText('View another member')).toBeNull();
 });
 it('saves a menu reassignment and restores the original owner and lock on Undo',async()=>{
  const onMove=vi.fn().mockResolvedValueOnce(4).mockResolvedValueOnce(5);
  const {rerender}=render(<TeamBoard {...props} onMove={onMove}/>);
  fireEvent.click(screen.getByRole('button',{name:'Options for 4a. AdaBoost'}));fireEvent.change(screen.getByLabelText('Move 4a. AdaBoost to'),{target:{value:'m2'}});
  await waitFor(()=>expect(onMove).toHaveBeenCalledWith('a','m2',true));
  await screen.findByRole('button',{name:'Undo'});
  rerender(<TeamBoard {...props} onMove={onMove} project={{...project,current_revision:4,revision:{...project.revision,requirements:[task('a','m2',1),task('b','m1',2)]}}}/>);
  fireEvent.click(screen.getByRole('button',{name:'Undo'}));await waitFor(()=>expect(onMove).toHaveBeenLastCalledWith('a','m1',false));
 });
 it('does not claim a failed move succeeded or offer Undo',async()=>{
  render(<TeamBoard {...props} onMove={vi.fn().mockRejectedValue(new Error('Revision changed. Reload.'))}/>);
  fireEvent.click(screen.getByRole('button',{name:'Options for 4a. AdaBoost'}));fireEvent.click(screen.getByRole('button',{name:'Unassign task'}));
  expect(await screen.findByRole('alert')).toHaveTextContent('Revision changed');expect(screen.queryByRole('button',{name:'Undo'})).toBeNull();
  expect(within(screen.getByRole('region',{name:'Amine’s tasks'})).getAllByRole('article')).toHaveLength(2);
 });
 it('moves immediately during a slow save, updates shares, and rolls back on failure',async()=>{
  let reject!:(error:Error)=>void;
  const onMove=vi.fn(()=>new Promise<number>((_,r)=>{reject=r;}));
  render(<TeamBoard {...props} onMove={onMove}/>);
  fireEvent.click(screen.getByRole('button',{name:'Options for 4a. AdaBoost'}));
  fireEvent.change(screen.getByLabelText('Move 4a. AdaBoost to'),{target:{value:'m2'}});
  expect(within(screen.getByRole('region',{name:'Maya’s tasks'})).getByRole('article')).toHaveTextContent('AdaBoost');
  expect(within(screen.getByRole('region',{name:'Maya’s tasks'})).getByText('About 50% of the work')).toBeVisible();
  expect(screen.getByRole('status')).toHaveTextContent('Saving move');
  expect(screen.getByRole('button',{name:'Saving…'})).toBeDisabled();
  expect(screen.queryByRole('button',{name:'Undo'})).toBeNull();
  await act(async()=>reject(new Error('Save failed')));
  expect(within(screen.getByRole('region',{name:'Amine’s tasks'})).getAllByRole('article')).toHaveLength(2);
  expect(within(screen.getByRole('region',{name:'Maya’s tasks'})).queryByRole('article')).toBeNull();
  expect(screen.getByRole('alert')).toHaveTextContent('Save failed');
 });
 it('keeps unassigned work visible and blocks sharing',()=>{
  render(<TeamBoard {...props} project={{...project,revision:{...project.revision,requirements:[task('a',null,1),task('b','m1',2)]}}}/>);
  expect(screen.getByRole('region',{name:'Unassigned tasks'})).toHaveTextContent('AdaBoost');expect(screen.getByRole('button',{name:'Confirm split →'})).toBeDisabled();
 });
 it('accepts an internal task drag, but ignores foreign drag data',async()=>{
  const onMove=vi.fn().mockResolvedValue(4);render(<TeamBoard {...props} onMove={onMove}/>);
  const card=screen.getByRole('article',{name:'4a · AdaBoost'}),column=screen.getByRole('region',{name:'Maya’s tasks'});
  const data=new Map();const dataTransfer={setData:(k:string,v:string)=>data.set(k,v),getData:(k:string)=>data.get(k)||'',effectAllowed:'',dropEffect:''};
  fireEvent.drop(column,{dataTransfer});expect(onMove).not.toHaveBeenCalled();
  fireEvent.dragStart(card,{dataTransfer});fireEvent.dragOver(column,{dataTransfer});expect(column).toHaveClass('is-drop-target');fireEvent.drop(column,{dataTransfer});
  await waitFor(()=>expect(onMove).toHaveBeenCalledWith('a','m2',true));
 });
 it('does not invent assignment numbering from internal IDs',()=>{
  expect(taskHeadline({...task('a','m1',1),id:'P00042',title:'Build the model'},project)).toEqual({label:'Page 1',title:'Build the model'});
  expect(taskHeadline({...task('a','m1',1),title:'Part II — One essay'},project)).toEqual({label:'Part II',title:'One essay'});
 });
});
