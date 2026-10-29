import {describe,it,expect,vi} from 'vitest';
import {render,screen,fireEvent} from '@testing-library/react';
import {ApiError} from './api';
import {ErrorNotice} from './ErrorNotice';
import {hasAllocation,Revision} from './types';

describe('approval guidance',()=>{
 it('keeps hundreds of validation failures readable without dropping details',()=>{
  const details=Array.from({length:483},(_,i)=>[`r${i+1}: unassigned requirement.`,`r${i+1}: source classification needs review.`]).flat();
  const error=new ApiError([...details,'Review extraction warnings.','Resolve a planning ambiguity.']);
  expect(error.message.length).toBeLessThan(220);
  expect(error.message).toContain('483 requirements need an owner.');
  expect(error.message).toContain('483 source classifications need review.');
  const dismiss=vi.fn();
  render(<ErrorNotice error={error} dismiss={dismiss}/>);
  expect(screen.getByText('r483: unassigned requirement.')).not.toBeVisible();
  fireEvent.click(screen.getByText('View all 968 validation details'));
  expect(screen.getByText('r483: unassigned requirement.')).toBeVisible();
  expect(screen.getByText('Resolve a planning ambiguity.')).toBeVisible();
  expect(screen.getAllByRole('listitem')).toHaveLength(968);
  fireEvent.click(screen.getByRole('button',{name:'Dismiss error'}));expect(dismiss).toHaveBeenCalledOnce();
 });
 it('recognizes untouched extraction, generated plans, and manual review independently of ownership',()=>{
  const rev={format_version:1,requirements:[{category:'assignable',owner:null,needs_review:true}]} as Revision;
  expect(hasAllocation(rev)).toBe(false);
  expect(hasAllocation({...rev,format_version:3})).toBe(true);
  expect(hasAllocation({...rev,requirements:rev.requirements.map(r=>({...r,needs_review:false}))})).toBe(true);
  expect(hasAllocation({...rev,requirements:rev.requirements.map(r=>({...r,category:'shared'}))})).toBe(true);
  expect(hasAllocation({...rev,requirements:rev.requirements.map(r=>({...r,owner:'m1'}))})).toBe(true);
 });
});
