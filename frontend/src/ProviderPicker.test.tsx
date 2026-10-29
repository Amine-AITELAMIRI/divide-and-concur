import {afterEach,describe,it,expect,vi} from 'vitest';
import {render,screen,fireEvent,cleanup} from '@testing-library/react';
import {ProviderPicker} from './ProviderPicker';
import type {AIStatus} from './types';
afterEach(cleanup);
const status:AIStatus={provider:'gemini',provider_label:'Google Gemini',model:'gemini-3.8-flash',key_configured:false,test_provider:false,input_token_limit:90000,providers:[{id:'openai',label:'OpenAI',model:'gpt-6-astra',key_env:'OPENAI_API_KEY',key_configured:true},{id:'gemini',label:'Google Gemini',model:'gemini-3.8-flash',key_env:'GEMINI_API_KEY',key_configured:false}]};
describe('provider control',()=>{
 it('shows Gemini missing-key setup and free-tier disclosure',()=>{
  render(<ProviderPicker status={status} selected="gemini" disabled={false} onChange={()=>{}}/>);
  expect(screen.getByRole('combobox',{name:'AI provider'})).toHaveValue('gemini');
  expect(screen.getByText('GEMINI_API_KEY')).toBeVisible();
  expect(screen.getByText(/Free-tier prompts/)).toBeVisible();
  expect(screen.queryByText('Server key configured')).toBeNull();
 });
 it('selects only the explicitly chosen provider',()=>{
  const change=vi.fn();
  render(<ProviderPicker status={status} selected="gemini" disabled={false} onChange={change}/>);
  fireEvent.change(screen.getByRole('combobox'),{target:{value:'openai'}});
  expect(change).toHaveBeenCalledWith('openai');
 });
 it('shows configured key state without a credential value',()=>{
  render(<ProviderPicker status={status} selected="openai" disabled={false} onChange={()=>{}}/>);
  expect(screen.getByText('Server key configured')).toBeVisible();
  expect(screen.queryByText(/Add.*API_KEY/)).toBeNull();
 });
 it('locks provider selection during an analysis and labels mocked runs',()=>{
  render(<ProviderPicker status={{...status,test_provider:true}} selected="gemini" disabled onChange={()=>{}}/>);
  expect(screen.getByRole('combobox')).toBeDisabled();
  expect(screen.getByText('Mock provider · test environment')).toBeVisible();
 });
});
