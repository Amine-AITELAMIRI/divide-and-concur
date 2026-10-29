import {Sparkles,Check,KeyRound} from 'lucide-react';
import type {AIStatus,ProviderId} from './types';

export function ProviderPicker({status,selected,disabled,onChange}:{status:AIStatus|null;selected:ProviderId;disabled:boolean;onChange:(id:ProviderId)=>void}){
 if(!status)return null;
 const provider=status.providers.find(p=>p.id===selected);
 if(!provider)return null;
 return <section className="provider-controls" aria-label="AI provider configuration">
  <div className="provider-choice"><Sparkles size={15}/><label htmlFor="ai-provider">AI provider</label><select id="ai-provider" aria-label="AI provider" value={selected} disabled={disabled} onChange={e=>onChange(e.target.value as ProviderId)}>{status.providers.map(p=><option key={p.id} value={p.id}>{p.label}</option>)}</select><span className="provider-model">{provider.model}</span></div>
  <div className={'provider-key-status '+(provider.key_configured?'configured':'missing')} role="status">{status.test_provider?<span>Mock provider · test environment</span>:provider.key_configured?<><Check size={13}/> Server key configured</>:<><KeyRound size={13}/><span>Add <code>{provider.key_env}</code> to <code>.env.local</code>, then restart the server.</span></>}</div>
  {selected==='gemini'&&<div className="provider-disclosure">Free-tier limits depend on your Google project. Free-tier prompts may be used to improve Google products. <a href="https://ai.google.dev/gemini-api/docs/pricing" target="_blank" rel="noreferrer">Google's data and pricing details ↗</a></div>}
 </section>;
}
