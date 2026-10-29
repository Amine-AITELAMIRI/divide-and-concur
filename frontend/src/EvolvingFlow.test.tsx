import {cleanup,fireEvent,render,screen} from '@testing-library/react';
import {afterEach,expect,it,vi} from 'vitest';
import {TeamSetup,equalShares} from './EvolvingFlow';
const members=[{id:'a',name:'Amine',target:50,color:'#123456'},{id:'b',name:'Maya',target:50,color:'#654321'}];
afterEach(cleanup);
it('keeps optional details closed and submits the team and deadline in one action',()=>{
 const submit=vi.fn();render(<TeamSetup members={members} busy={false} onSubmit={submit}/>);
 expect(screen.queryByLabelText('Project deadline')).toBeNull();expect(screen.queryByLabelText('Member 1 target')).toBeNull();
 fireEvent.click(screen.getByText('+ Add a deadline'));fireEvent.change(screen.getByLabelText('Project deadline'),{target:{value:'2026-12-10'}});
 fireEvent.click(screen.getByRole('button',{name:'Make our split →'}));expect(submit).toHaveBeenCalledWith(members,'2026-12-10');
});
it('rebalances equal shares on count changes without losing names, and blocks blank names',()=>{
 const submit=vi.fn();render(<TeamSetup members={members} busy={false} onSubmit={submit}/>);
 fireEvent.click(screen.getByLabelText('Add a member'));expect(screen.getByLabelText('Member 1 name')).toHaveValue('Amine');
 expect(screen.getByRole('button',{name:'Make our split →'})).toBeDisabled();
 fireEvent.change(screen.getByLabelText('Member 3 name'),{target:{value:'   Sam   '}});fireEvent.click(screen.getByRole('button',{name:'Make our split →'}));
 const sent=submit.mock.calls[0][0];expect(sent.reduce((n:number,m:any)=>n+m.target,0)).toBe(100);expect(sent[2].name).toBe('Sam');
 for(let n=1;n<=8;n++)expect(equalShares(Array.from({length:n},()=>members[0])).reduce((s,m)=>s+Math.round(m.target*100),0)).toBe(10000);
});
it('blocks invalid custom totals and preserves a custom distribution when editing',()=>{
 render(<TeamSetup members={[{...members[0],target:60},{...members[1],target:40}]} deadline="2026-12-10" busy={false} editing onSubmit={vi.fn()}/>);
 expect(screen.getByLabelText('Member 1 target')).toHaveValue(60);expect(screen.getByLabelText('Project deadline')).toHaveValue('2026-12-10');
 fireEvent.change(screen.getByLabelText('Member 2 target'),{target:{value:'50'}});expect(screen.getByRole('button',{name:'Save team & return'})).toBeDisabled();
 fireEvent.click(screen.getByRole('button',{name:'Use equal shares'}));expect(screen.getByRole('button',{name:'Save team & return'})).toBeEnabled();
});
