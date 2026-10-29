export class ApiError extends Error {
 constructor(readonly details:string[]){
  const unassigned=details.filter(x=>/^.+: unassigned requirement\.$/.test(x));
  const review=details.filter(x=>/^.+: source classification needs review\.$/.test(x));
  const summaries=[
   ...(unassigned.length?[`${unassigned.length} requirement${unassigned.length===1?' needs':'s need'} an owner.`]:[]),
   ...(review.length?[`${review.length} source classification${review.length===1?' needs':'s need'} review.`]:[]),
   ...details.filter(x=>!unassigned.includes(x)&&!review.includes(x)),
  ];
  super(summaries.slice(0,3).join(' ')+(summaries.length>3?` ${summaries.length-3} more issues; open details to review.`:''));
  this.name='ApiError';
 }
}

export async function api<T>(path:string, options:RequestInit={}):Promise<T>{
 const r=await fetch('/api'+path,{...options,headers:options.body instanceof FormData?{}:{'Content-Type':'application/json',...options.headers}});

 if(!r.ok){const body=await r.json().catch(()=>({detail:'Server could not complete this request.'}));const d=body.detail;throw new ApiError(Array.isArray(d)?d.map(x=>typeof x==='string'?x:String(x.msg||'Invalid value.')):[String(d||r.statusText)]);}
 return r.json();
}
