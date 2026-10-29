import {render,screen,cleanup} from '@testing-library/react';
import {afterEach,it,expect} from 'vitest';
import {ProposalGuidance} from './ProposalGuidance';
import {Project} from './types';
afterEach(cleanup);
const project={current_revision:2,source:{passages:Array(483)},jobs:[]} as unknown as Project;
function withJob(status:string,details:object){return {...project,jobs:[{id:'j',base:2,status,stage:'',error:null,details:JSON.stringify({base_revision:2,...details})}]}}
it('directs a saved invalid plan to repair rather than another generation',()=>{
 render(<ProposalGuidance project={withJob('failed',{checkpoint_id:'cp',resume_available:false})}/>);
 expect(screen.getByRole('status')).toHaveTextContent('Your proposal is saved and needs repair.');
 expect(screen.getByRole('status')).toHaveTextContent('Choose Repair draft');
 expect(screen.getByRole('status')).not.toHaveTextContent('Save your team names');
});
it('distinguishes resume from active repair',()=>{
 const {rerender}=render(<ProposalGuidance project={withJob('failed',{checkpoint_id:'cp',resume_available:true})}/>);
 expect(screen.getByRole('status')).toHaveTextContent('Choose Resume verification');
 rerender(<ProposalGuidance project={withJob('running',{operation:'repair'})}/>);
 expect(screen.getByRole('status')).toHaveTextContent('Repairing your saved proposal');
});
it('does not use old checkpoint failures for a newer revision',()=>{
 render(<ProposalGuidance project={{...withJob('failed',{checkpoint_id:'cp'}),current_revision:3}}/>);
 expect(screen.getByRole('status')).toHaveTextContent('Next: generate your team’s proposal');
});
