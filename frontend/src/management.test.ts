import {beforeEach,it,expect,vi,afterEach} from 'vitest';
import {savedProjects,rememberProject,forgetProject,managementParts} from './management';
beforeEach(()=>{localStorage.clear();vi.useFakeTimers();vi.setSystemTime(new Date('2026-11-04T15:00:00Z'));});
afterEach(()=>vi.useRealTimers());
it('remembers only private browser links, replaces updates, and prunes expired metadata',()=>{
 const p={id:'a'.repeat(32),name:'Assignment',url:'/#/manage/'+ 'a'.repeat(32)+'/secret-capability',expires_at:'2026-11-05T15:00:00Z'};
 rememberProject(p);rememberProject({...p,name:'Updated'});expect(savedProjects()).toHaveLength(1);expect(savedProjects()[0].name).toBe('Updated');
 vi.setSystemTime(new Date('2026-11-06T15:00:00Z'));expect(savedProjects()).toEqual([]);expect(localStorage.getItem('organizer.private-projects.v1')).toBe('[]');
});
it('management secrets live in fragments, and public links cannot be opened as management links',()=>{
 const id='a'.repeat(32),url='https://example.com/#/manage/'+id+'/private-secret';
 expect(managementParts(url)).toEqual({project_id:id,token:'private-secret'});
 expect(managementParts('https://example.com/#/share/public-secret')).toBeNull();
 rememberProject({id,name:'Assignment',url,expires_at:'2026-12-01T00:00:00Z'});forgetProject(id);expect(savedProjects()).toEqual([]);
});
