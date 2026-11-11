import {test,expect} from '@playwright/test';
import path from 'node:path';
import {execFileSync} from 'node:child_process';

test('no accounts: private capability, public read-only publication, renewal and permanent deletion',async({page,browser})=>{
 await page.goto('/');await expect(page.getByRole('heading',{name:/Less organizing/})).toBeVisible();
 await expect(page.getByLabel('Password',{exact:true})).toHaveCount(0);
 await page.getByLabel('Upload assignment PDF').setInputFiles(path.resolve('../output/fixtures/research-assignment.pdf'));
 await page.getByRole('button',{name:'Continue →',exact:true}).click();
 await page.getByLabel('Member 1 name').fill('Amine');await page.getByLabel('Member 2 name').fill('Maya');
 
 await page.getByRole('button',{name:'Make our split →'}).click();await expect(page.getByRole('button',{name:'Confirm split →'})).toBeVisible();
 const management=page.url(),pid=new URL(management).hash.split('/')[2],base='/api/projects/'+pid;
 await page.getByRole('button',{name:'Confirm split →'}).click();
 await expect(page.getByRole('button',{name:'Copy team link'})).toBeVisible();
 
 const publicLink=new URL((await page.getByRole('link',{name:'Preview team view ↗'}).getAttribute('href'))!,page.url()).href;
 const visitor=await browser.newContext();const guest=await visitor.newPage();await guest.goto(publicLink);
 await expect(guest.getByRole('heading',{name:/Find your name/})).toBeVisible();
 expect((await visitor.request.get(base)).status()).toBe(401);expect((await visitor.request.delete(base)).status()).toBe(401);
 await guest.getByRole('button',{name:/View brief/}).filter({has:guest.getByRole('heading',{name:'Amine'})}).click();
 await expect(guest.getByLabel('Assign task to')).toHaveCount(0);
 // A separate browser can manage only after opening the private link.
 const ownerContext=await browser.newContext();const owner=await ownerContext.newPage();await owner.goto(management);
 await expect(owner.getByRole('button',{name:'Share with team'})).toBeVisible();await owner.reload();
 await expect(owner.getByRole('button',{name:'Share with team'})).toBeVisible();
 await owner.getByRole('button',{name:'Share with team'}).click();await owner.getByText('Manage project',{exact:true}).click();
 await expect(owner.getByLabel('Private management link')).toHaveValue(management);
 const before=(await (await owner.request.get(base)).json()).expires_at;
 await owner.getByRole('button',{name:'Keep for another 30 days'}).click();
 await expect.poll(async()=>(await (await owner.request.get(base)).json()).expires_at).not.toBe(before);
 await owner.getByRole('button',{name:'Delete project',exact:true}).click();
 await owner.getByRole('button',{name:'Delete permanently'}).click();
 await expect(owner.getByRole('heading',{name:/Less organizing/})).toBeVisible();
 await guest.reload();await expect(guest.getByRole('heading',{name:'This brief is unavailable.'})).toBeVisible();
 await owner.goto(management);await expect(owner.getByRole('alert')).toContainText('invalid, expired or deleted');
 await ownerContext.close();await visitor.close();
});

test('expiry invalidates both links and removes stored project data',async({page,browser})=>{
 await page.goto('/');await page.getByLabel('Upload assignment PDF').setInputFiles(path.resolve('../output/fixtures/research-assignment.pdf'));
 await page.getByRole('button',{name:'Continue →',exact:true}).click();
 await page.getByRole('button',{name:'Make our split →'}).click();
 await expect(page.getByRole('button',{name:'Confirm split →'})).toBeVisible();await page.getByRole('button',{name:'Confirm split →'}).click();
 
 const link=new URL((await page.getByRole('link',{name:'Preview team view ↗'}).getAttribute('href'))!,page.url()).href,management=page.url(),pid=new URL(management).hash.split('/')[2];
 const guest=await browser.newContext();const viewer=await guest.newPage();await viewer.goto(link);await expect(viewer.getByRole('heading',{name:/Find your name/})).toBeVisible();
 // Move only the persisted expiry for this isolated test fixture; no production test endpoint.
 execFileSync('python3',['-c',"import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); c.execute(\"UPDATE projects SET expires_at='2000-01-01T00:00:00+00:00' WHERE id=?\",(sys.argv[2],)); c.commit()",path.resolve('../output/e2e-data/organizer.sqlite3'),pid]);
 await viewer.reload();await expect(viewer.getByRole('heading',{name:'This brief is unavailable.'})).toBeVisible();
 await page.reload();await expect(page.getByRole('alert')).toContainText('invalid, expired or deleted');
 const fs=await import('node:fs');expect(fs.existsSync(path.resolve('../output/e2e-data/'+pid))).toBeFalsy();
 await guest.close();
});
