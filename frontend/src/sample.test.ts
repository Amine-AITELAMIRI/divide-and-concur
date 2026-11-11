import {afterEach,expect,it,vi} from 'vitest';
import {sampleFile,sampleMembers,SAMPLE_URL} from './sample';
afterEach(()=>vi.unstubAllGlobals());
it('loads the real static PDF as an ordinary upload file',async()=>{
 const blob={slice:()=>({text:async()=>'%PDF-1.7'})};
 const fetch=vi.fn().mockResolvedValue({ok:true,blob:async()=>blob});vi.stubGlobal('fetch',fetch);
 const file=await sampleFile();expect(fetch).toHaveBeenCalledWith(SAMPLE_URL);
 expect(file.name).toBe('The Midnight Shuttle Challenge.pdf');expect(file.type).toBe('application/pdf');
});
it('reports missing samples and HTML fallback without uploading them',async()=>{
 vi.stubGlobal('fetch',vi.fn().mockResolvedValue({ok:false}));await expect(sampleFile()).rejects.toThrow('sample could not be loaded');
 vi.stubGlobal('fetch',vi.fn().mockResolvedValue({ok:true,blob:async()=>({slice:()=>({text:async()=>'<html'})})}));await expect(sampleFile()).rejects.toThrow('sample could not be loaded');
});
it('starts with three editable names and shares totaling exactly 100',()=>{
 const members=sampleMembers();expect(members.map(m=>m.name)).toEqual(['Maya','Noah','Lina']);
 expect(members.reduce((sum,m)=>sum+Math.round(m.target*100),0)).toBe(10000);
 expect(new Set(members.map(m=>m.id)).size).toBe(3);
});
