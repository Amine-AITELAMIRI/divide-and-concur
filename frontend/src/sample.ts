import {COLORS, type Member} from './types';

export const SAMPLE_URL = '/samples/midnight-shuttle.pdf';
export const SAMPLE_NAME = 'The Midnight Shuttle Challenge';

export async function sampleFile(): Promise<File> {
 const response = await fetch(SAMPLE_URL);
 if (!response.ok) throw new Error('The sample could not be loaded. Please try again or choose your own file.');
 const blob = await response.blob();
 // Static hosts can return the app HTML for a missing asset.
 if (!(await blob.slice(0, 5).text()).startsWith('%PDF-'))
  throw new Error('The sample could not be loaded. Please try again or choose your own file.');
 return new File([blob], SAMPLE_NAME + '.pdf', {type:'application/pdf'});
}

export function sampleMembers(): Member[] {
 return ['Maya','Noah','Lina'].map((name,i)=>({id:crypto.randomUUID(),name,target:i===2?33.34:33.33,color:COLORS[i]}));
}
