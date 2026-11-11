import {openAllocationEditor} from './board';
import {test,expect} from '@playwright/test';
import path from 'node:path';
import {organizerLogin} from './auth';
test('fresh image upload, automatic proposal, deadline, publication, export and reassignment',async({page,browser})=>{
 await organizerLogin(page);await page.goto('/');
 await page.getByLabel('Upload assignment PDF').setInputFiles(path.resolve('../output/fixtures/research-assignment.png'));
 await page.getByRole('button',{name:'Continue →',exact:true}).click();
 await page.getByLabel('Member 1 name').fill('Amine');await page.getByLabel('Member 2 name').fill('Maya');
 await page.getByRole('button',{name:'+ Add a deadline',exact:true}).click();await page.getByLabel('Project deadline').fill('2026-11-20');
 
 await page.getByRole('button',{name:'Make our split →'}).click();
 await expect(page.getByRole('button',{name:'Confirm split →'})).toBeVisible();
 await expect(page.getByText('Due Nov 20, 2026')).toBeVisible();
 const pid=new URL(page.url()).hash.split('/')[2],base='/api/projects/'+pid;
 const generated=await (await page.request.get(base)).json();
 expect(generated.source.upload_kind).toBe('image');expect(generated.validation).toEqual([]);
 expect(generated.revision.requirements.filter((r:any)=>r.category==='assignable').length).toBe(4);
 await page.locator('.board-task').first().getByRole('button').click();await page.getByRole('button',{name:'View instructions',exact:true}).click();await expect(page.getByRole('img',{name:'Original source excerpt, page 1'})).toBeVisible();await page.getByRole('button',{name:'Back to the split'}).click();
 await page.getByRole('button',{name:'Confirm split →'}).click();
 const download=page.waitForEvent('download');await page.getByText('Manage project',{exact:true}).click();await page.getByRole('button',{name:'Export ZIP'}).click();await (await download).saveAs(path.resolve('../output/qa/image-deadline.zip'));
 
 const share=new URL((await page.getByRole('link',{name:'Preview team view ↗'}).getAttribute('href'))!,page.url()).href;
 const guest=await browser.newContext();const member=await guest.newPage();await member.goto(share);
 await expect(member.getByText('Due Nov 20, 2026')).toBeVisible();
 await member.getByRole('button',{name:/View brief/}).filter({has:member.getByRole('heading',{name:'Amine'})}).click();
 await expect(member.getByRole('article',{name:'Shared instructions'})).toBeVisible();
 await member.locator('.index-desktop-tasks button').nth(1).click();
 await expect(member.getByRole('img',{name:'Original source excerpt, page 1'})).toBeVisible();
 await expect(member.getByLabel('Assign task to')).toHaveCount(0);
 await member.screenshot({path:path.resolve('../output/qa/image-member-desktop.png'),fullPage:true,animations:'disabled'});
 await member.setViewportSize({width:390,height:844});await member.screenshot({path:path.resolve('../output/qa/image-member-mobile.png'),fullPage:true,animations:'disabled'});
 expect(await member.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
 // No generated task was manually fixed before approval, publication or export.
 expect((await (await page.request.get(base)).json()).revision).toEqual(generated.revision);
 // A deliberate organizer edit creates a new draft and leaves the shared version intact.
 await page.getByRole('button',{name:'Back to tasks'}).click();await page.locator('.board-task').first().getByRole('button').click();await page.getByRole('combobox',{name:/Move .* to/}).selectOption(generated.revision.members[1].id);
 await expect.poll(async()=>(await (await page.request.get(base)).json()).current_revision).toBe(5);await page.reload();
 const edited=await (await page.request.get(base)).json();expect(edited.approved_revision).toBeNull();
 expect(edited.revision.requirements).not.toEqual(generated.revision.requirements);
 await member.reload();const token=new URL(share).hash.split('/').at(-1);
 expect((await (await guest.request.get('/api/shared/'+token)).json()).revision_number).toBe(generated.current_revision);
 await openAllocationEditor(page);await page.getByRole('button',{name:'Team & shares',exact:true}).click();
 await page.getByLabel('Project deadline').fill('2026-12-01');await page.getByRole('button',{name:'Save team & shares'}).click();
 await page.reload();expect((await (await page.request.get(base)).json()).revision.project_deadline).toBe('2026-12-01');
 await member.reload();await expect(member.getByText('Due Nov 20, 2026')).toBeVisible();
 await guest.close();
});
