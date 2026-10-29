import {describe,it,expect,vi} from 'vitest';
import {render,screen,fireEvent} from '@testing-library/react';
import {RequirementCard,displayBox} from './main';
import {Project,quote} from './types';

describe('source rendering',()=>{
 it('slices source with Unicode code point offsets',()=>{expect(quote({text:'A😀BC'} as any,{passage_id:'p',start:1,end:3})).toBe('😀B');});
 it.each([[0,[10,20,30,40]],[90,[760,10,780,30]],[180,[570,760,590,780]],[270,[20,570,40,590]]])('maps source crop-relative coordinates for rotation %s',(rotation,expected)=>{
  const page={width:rotation===90||rotation===270?800:600,height:rotation===90||rotation===270?600:800,rotation:rotation as number};
  expect(displayBox([[10,20,30,40]],page)).toEqual(expected);
 });
 it('renders exact source and owner name; edit and select are separate actions',()=>{
 const req={id:'r1',refs:[{passage_id:'p1',start:0,end:14}],context_refs:[],category:'assignable',owner:'m1',effort:2,rationale:'DO NOT EXPORT THIS',inseparable:false,needs_review:true} as const;
 const p={source:{passages:[{id:'p1',page:2,text:'Exact passage. trailing text'}]},revision:{members:[{id:'m1',name:'Amine',color:'#3D6CC6'}]}} as unknown as Project;
 const select=vi.fn(),edit=vi.fn();
 render(<RequirementCard project={p} requirement={req as any} selected={false} checked={false} onCheck={()=>{}} onSelect={select} onEdit={edit}/>);
 expect(screen.getByText('Exact passage.')).toBeInTheDocument();
 expect(screen.getByText('Amine')).toBeInTheDocument();
 expect(screen.queryByText('DO NOT EXPORT THIS')).toBeNull();
 fireEvent.click(screen.getByRole('button',{name:/Review & edit/}));
 expect(edit).toHaveBeenCalledOnce();expect(select).not.toHaveBeenCalled();
 fireEvent.click(screen.getByText('Exact passage.'));expect(select).toHaveBeenCalledOnce();
 });
});
