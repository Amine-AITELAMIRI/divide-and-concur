import {it,expect} from 'vitest';
import {render,screen,cleanup} from '@testing-library/react';
import {ScoreDetails} from './Planning';
import type {Project,Requirement,Scores} from './types';
it('does not present a product of unverified compute quantities as a workload count',()=>{
 const scores=Object.fromEntries(['implementation','experiment_preparation','analysis_writing','verification','integration'].map(k=>[k,{low:1,likely:2,high:3,rationale:'Test'}])) as Scores;
 const r={id:'work',refs:[],context_refs:[],category:'assignable',owner:null,rationale:'',inseparable:false,needs_review:false,effort:10,scope:'required',tasks:[{id:'t',title:'Task',origin:'stated',necessity:'Required',refs:[],criteria:[],scores,compute:{factors:[{label:'images',value:10000},{label:'validation images',value:5000}],unit:'rows and features',dimensions:'',sequential:'',reuse:'',assumptions:''}}]} as Requirement;
 const project={source:{passages:[]},revision:{dependencies:[],planning_issues:[]}} as unknown as Project;
 render(<ScoreDetails r={r} project={project}/>);
 expect(screen.getByText(/Factors listed separately/)).toBeInTheDocument();
 expect(screen.queryByText(/50,000,000/)).toBeNull();
 cleanup();
 r.tasks![0].compute_count_confirmed=true;r.tasks![0].compute={...r.tasks![0].compute,factors:[{label:'configs',value:40},{label:'trees',value:100},{label:'depth regimes',value:2}],unit:'constituent tree fits'};
 render(<ScoreDetails r={r} project={project}/>);
 expect(screen.getByText(/8,000 constituent tree fits/)).toBeInTheDocument();
});
