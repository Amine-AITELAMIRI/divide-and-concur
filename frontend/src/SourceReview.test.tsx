import {render,screen,cleanup} from '@testing-library/react';
import {afterEach,it,expect} from 'vitest';
import {SourceReview} from './SourceReview';
import {Project} from './types';
afterEach(cleanup);
it('shows the actual visual check without claiming images were unread',()=>{
 const project={current_revision:3,revision:{notes:['AI visual review, page 2: Diagram matches the listed states.'],extraction_acknowledged:false,review_decisions:{}},source:{passages:[]},source_checks:[],layout:{formatting:[],findings:[{id:'extraction-0',page:2,severity:'review',kind:'extraction',message:'Image-only instructions are not analyzed.'}]}} as unknown as Project;
 render(<SourceReview project={project} save={async()=>{}} jump={()=>{}} busy={false}/>);
 expect(screen.getByText(/Diagram matches/)).toBeInTheDocument();
 expect(screen.queryByText('Image-only instructions are not analyzed.')).not.toBeInTheDocument();
 expect(screen.getByLabelText('I reviewed the original and extraction warnings')).not.toBeChecked();
});
it('shows automatic table outcomes without demanding a manual decision for advisories',()=>{
 const project={current_revision:3,revision:{notes:[],extraction_acknowledged:false,review_decisions:{}},source:{sha256:'source',passages:[]},source_checks:[],layout:{formatting:[],findings:[{id:'layout-code-1',page:1,severity:'review',kind:'code_boundary',message:'Possible clipped cell',automatic_review:{outcome:'advisory',observation:'The API example is clipped, but the named task and input columns are readable.'}}]}} as unknown as Project;
 render(<SourceReview project={project} save={async()=>{}} jump={()=>{}} busy={false}/>);
 expect(screen.getByText('Automatically checked · advisory')).toBeInTheDocument();
 expect(screen.queryByRole('button',{name:'Record source review'})).not.toBeInTheDocument();
 expect(screen.getByText(/named task and input columns are readable/)).toBeInTheDocument();
});
it('keeps uncertain wording visible without asking for a manual waiver',()=>{
 const project={current_revision:3,revision:{notes:[],extraction_acknowledged:true,review_decisions:{}},source:{passages:[]},source_checks:[{id:'local-obligation-question',message:'The table heading may describe the example rather than request a report.',allocation_impact:'advisory',severity:'review',refs:[]}] } as unknown as Project;
 render(<SourceReview project={project} save={async()=>{}} jump={()=>{}} busy={false}/>);
 expect(screen.getByText('Advisory · does not block approval')).toBeInTheDocument();
 expect(screen.getByText(/table heading may describe/)).toBeInTheDocument();
 expect(screen.queryByRole('button',{name:'Save review decision'})).not.toBeInTheDocument();
 expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
});
