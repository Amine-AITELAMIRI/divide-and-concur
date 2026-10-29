import {AlertCircle,X} from 'lucide-react';
import {ApiError} from './api';

export function ErrorNotice({error,dismiss,reload}:{error:Error;dismiss:()=>void;reload?:()=>void}){
 return <div className="error error-notice" role="alert"><AlertCircle size={18}/><div className="error-message"><span>{error.message}</span>{error instanceof ApiError&&error.details.length>1&&<details><summary>View all {error.details.length} validation details</summary><ul>{error.details.map((detail,i)=><li key={i}>{detail}</li>)}</ul></details>}</div><button onClick={dismiss} aria-label="Dismiss error"><X size={16}/></button>{reload&&<button onClick={reload}>Reload saved revision</button>}</div>;
}
