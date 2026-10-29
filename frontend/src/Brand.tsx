/** Shared identity for the organizer and public member views. */
export const BRAND_NAME = 'Divide & Concur';
export function Brand(){
 return <span className="brand-identity"><img className="brand-mark" src="/brand/divide-concur-team-mark.png" alt="" width="32" height="32"/><span className="brand-name">{BRAND_NAME}</span></span>;
}
