import type {BeforeSendEvent} from '@vercel/analytics/react';

// Capability links live in the hash. Never forward a raw URL or custom event.
export function anonymousPageview(event: BeforeSendEvent, hash = location.hash): BeforeSendEvent | null {
 if(event.type !== 'pageview') return null;
 const origin = new URL(event.url).origin;
 const path = hash.startsWith('#/share/') ? '/team' : hash.startsWith('#/manage/') ? '/workspace' : '/';
 return {type:'pageview', url:origin + path};
}
