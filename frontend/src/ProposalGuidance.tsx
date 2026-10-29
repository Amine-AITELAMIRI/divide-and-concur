import {Sparkles} from 'lucide-react';
import {Project} from './types';

export function proposalRecovery(project:Project){
 const job=project.jobs.find(j=>j.status==='running'||(j.base===project.current_revision||(()=>{try{return JSON.parse(j.details).base_revision===project.current_revision}catch{return false}})()));
 let details:{operation?:string;checkpoint_id?:string;resume_available?:boolean}={};
 try{details=JSON.parse(job?.details||'{}')}catch{/* Old jobs can lack metadata. */}
 return {job,details,available:job?.status==='failed'&&!!details.checkpoint_id};
}

export function ProposalGuidance({project}:{project:Project}){
 const {job,details,available}=proposalRecovery(project);
 let title='Next: generate your team’s proposal';
 let message=`Your PDF contains ${project.source.passages.length} extracted text passages. These are not assigned tasks yet. Save your team names, then choose Generate proposal. Review the resulting tasks before approving or publishing.`;
 if(job?.status==='running'){
  title=details.operation==='repair'?'Repairing your saved proposal…':details.operation==='resume'?'Resuming proposal verification…':'Building your team’s proposal…';
  message='Your saved source stays intact. Progress appears below; a complete, validated proposal is required before tasks can be assigned.';
 }else if(available){
  title=details.resume_available?'Your task catalog is saved. Verification needs to finish.':'Your proposal is saved and needs repair.';
  message=details.resume_available?'Choose Resume verification below to continue from the saved task catalog.':'Choose Repair draft below to correct the saved plan. You can inspect its tasks and validation findings before continuing. No need to generate from scratch.';
 }else if(job?.status==='failed'){
  title='Generation stopped before a complete proposal was ready.';
  message='Your PDF and team are saved. Review the error below, then choose Retry generation. No allocation has been applied.';
 }
 return <div className="next-step" role="status" aria-label="Next step"><Sparkles size={20}/><div><strong>{title}</strong><p>{message}</p></div></div>;
}
