import {render,screen,fireEvent,cleanup} from '@testing-library/react';
import {afterEach,expect,it,vi} from 'vitest';
import {JobPanel} from './JobPanel';
import type {Project} from './types';
const api=vi.hoisted(()=>vi.fn().mockResolvedValue({}));
vi.mock('./api',()=>({api}));
afterEach(()=>{cleanup();vi.clearAllMocks()});
const project={id:'p',current_revision:3,revision:{requirements:[{owner:'m1'}]},jobs:[]} as unknown as Project;
const props={busy:false,provider:'gemini' as const,action:async(fn:()=>Promise<void>)=>fn(),refresh:vi.fn().mockResolvedValue(undefined)};
it('marks an audit of an older revision outdated',()=>{
 render(<JobPanel {...props} project={{...project,jobs:[{id:'a',status:'completed',stage:'Audit ready',error:null,details:JSON.stringify({base_revision:2,audit:{summary:'Check the report',findings:[]}})}]}}/>);
 expect(screen.getByText(/AI check.*Outdated/)).toBeVisible();
});
it('offers explicit checkpoint repair against the saved revision',async()=>{
 render(<JobPanel {...props} project={{...project,jobs:[{id:'a',status:'failed',stage:'Repair draft available',error:'Local checks failed',details:JSON.stringify({base_revision:3,checkpoint_id:'cp',validation_errors:['Missing passage']})}]}}/>);
 fireEvent.click(screen.getByRole('button',{name:'Repair draft'}));
 expect(api).toHaveBeenCalledWith('/projects/p/analysis',expect.objectContaining({body:JSON.stringify({expected_revision:3,provider:'gemini',operation:'repair',checkpoint_id:'cp'})}));
});
it('shows elapsed time and cancels without generating again',()=>{
 render(<JobPanel {...props} project={{...project,jobs:[{id:'a',status:'running',stage:'Generating one draft',error:null,created:new Date(Date.now()-12000).toISOString(),details:'{}'}]}}/>);
 expect(screen.getByText(/12s \/ 120s/)).toBeVisible();
 fireEvent.click(screen.getByRole('button',{name:'Cancel'}));
 expect(api).toHaveBeenCalledWith('/projects/p/jobs/a/cancel',{method:'POST'});
 expect(screen.getByRole('button',{name:'Check this draft'})).toBeDisabled();
});
it('shows actual streamed progress without estimating a percentage',()=>{
 render(<JobPanel {...props} project={{...project,jobs:[{id:'a',status:'running',stage:'Receiving Gemini response',error:null,created:new Date().toISOString(),details:JSON.stringify({stream:{received_characters:1234,first_text_seconds:2.17}})}]}}/>);
 expect(screen.getByRole('status')).toHaveTextContent('First text after 2.17s · 1,234 characters received');
 expect(screen.getByRole('status')).toHaveTextContent('total size is not known yet');
});
it('shows the waiting stage before the first text arrives',()=>{
 render(<JobPanel {...props} project={{...project,jobs:[{id:'a',status:'running',stage:'Waiting for Gemini response',error:null,created:new Date().toISOString(),details:JSON.stringify({stream:{received_characters:0}})}]}}/>);
 expect(screen.getByRole('status')).toHaveTextContent('Waiting for the first response');
});
it('does not say it is still waiting after a failed attempt',()=>{
 render(<JobPanel {...props} project={{...project,jobs:[{id:'a',status:'failed',stage:'Retry available',error:'Deadline reached',details:JSON.stringify({stream:{received_characters:0}})}]}}/>);
 expect(screen.getByRole('status')).toHaveTextContent('No response text was received.');
});
it('does not present an older failed attempt as the status of a newer saved draft',()=>{
 render(<JobPanel {...props} project={{...project,jobs:[{id:'a',status:'failed',stage:'Repair draft available',error:'Old source-link error',details:JSON.stringify({base_revision:2,checkpoint_id:'old'})}]}}/>);
 expect(screen.queryByText('Old source-link error')).not.toBeInTheDocument();
 expect(screen.queryByRole('button',{name:'Repair draft'})).not.toBeInTheDocument();
 expect(screen.getByRole('button',{name:'Check this draft'})).toBeEnabled();
});
it('also suppresses legacy failures using their stored base revision',()=>{
 render(<JobPanel {...props} project={{...project,jobs:[{id:'old',base:1,status:'failed',stage:'Retry available',error:'Historical provider failure',details:'{}'}]}}/>);
 expect(screen.queryByText('Historical provider failure')).not.toBeInTheDocument();
});
it('offers a deliberate retry when generation failed before a checkpoint',()=>{
 render(<JobPanel {...props} project={{...project,jobs:[{id:'a',status:'failed',stage:'Retry available',error:'Deadline reached',details:JSON.stringify({base_revision:3,operation:'generate'})}]}}/>);
 expect(api).not.toHaveBeenCalled();
 fireEvent.click(screen.getByRole('button',{name:'Retry generation'}));
 expect(api).toHaveBeenCalledWith('/projects/p/analysis',expect.objectContaining({body:JSON.stringify({expected_revision:3,provider:'gemini',operation:'generate'})}));
});
