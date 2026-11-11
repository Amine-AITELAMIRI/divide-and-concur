import {expect,it} from 'vitest';
import {anonymousPageview} from './analytics';

it('strips capability tokens and query strings and excludes custom events',()=>{
 const event={type:'pageview' as const,url:'https://example.com/?secret=private#/manage/id/token'};
 expect(anonymousPageview(event,'#/manage/id/token')).toEqual({type:'pageview',url:'https://example.com/workspace'});
 expect(anonymousPageview(event,'#/share/token')?.url).toBe('https://example.com/team');
 expect(anonymousPageview({...event,type:'event'},'')).toBeNull();
 expect(anonymousPageview(event,'')?.url).toBe('https://example.com/');
});
