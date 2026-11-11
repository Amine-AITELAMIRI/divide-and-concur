import {test,expect} from '@playwright/test';
import path from 'node:path';

for(const [category,label] of [['academic','Academic assignment'],['research','Research & analysis'],['shared_project','Other shared project']]){
 test(`${category}: upload → category → team → split → public link`,async({page,browser})=>{
  await page.goto('/');
  await page.getByLabel('Upload assignment PDF').setInputFiles(path.resolve('../output/fixtures/research-assignment.pdf'));
  await expect(page.getByRole('heading',{name:'Choose what fits.'})).toBeVisible();
  await expect(page.getByRole('radio')).toHaveCount(3);
  await expect(page.getByLabel('Member 1 name')).toHaveCount(0);
  await page.getByRole('radio',{name:label,exact:true}).check();
  if(category==='shared_project')await page.getByRole('textbox',{name:'Describe your project (optional)'}).fill('We are volunteers planning a shared community project.');
  if(category==='academic'){
   await page.screenshot({path:path.resolve('../output/qa/category-desktop.png'),fullPage:true,animations:'disabled'});
   await page.setViewportSize({width:390,height:844});
   expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
   await page.screenshot({path:path.resolve('../output/qa/category-mobile.png'),fullPage:true,animations:'disabled'});
   await page.setViewportSize({width:1440,height:1050});
  }
  await page.getByRole('button',{name:'Continue →',exact:true}).click();
  await page.getByLabel('Member 1 name').fill('Maya');
  await page.getByLabel('Member 2 name').fill('Noah');
  await page.getByRole('button',{name:'← Project type',exact:true}).click();
  await expect(page.getByRole('radio',{name:label,exact:true})).toBeChecked();
  if(category==='shared_project')await expect(page.getByRole('textbox')).toHaveValue('We are volunteers planning a shared community project.');
  await page.getByRole('button',{name:'Continue →',exact:true}).click();
  await expect(page.getByLabel('Member 1 name')).toHaveValue('Maya');
  await page.reload();
  await expect(page.getByLabel('Member 1 name')).toHaveValue('Maya');
  const base='/api/projects/'+new URL(page.url()).hash.split('/')[2];
  expect((await (await page.request.get(base)).json()).revision.project_type).toBe(category);
  await page.getByRole('button',{name:'Make our split →'}).click();
  await expect(page.getByRole('heading',{name:'Your team. Your split.'})).toBeVisible();
  const generated=await (await page.request.get(base)).json();
  expect(generated.validation).toEqual([]);
  expect(generated.revision.project_type).toBe(category);
  expect(generated.revision.project_description).toBe(category==='shared_project'?'We are volunteers planning a shared community project.':'');
  expect(generated.metrics.unassigned).toEqual([]);
  expect(generated.revision.requirements.filter((r:any)=>r.category==='shared').every((r:any)=>r.effort===0)).toBe(true);
  await page.getByRole('button',{name:'Confirm split →'}).click();
  await expect(page.getByRole('heading',{name:'Invite your team'})).toBeVisible();
  const link=new URL((await page.getByRole('link',{name:'Preview team view ↗'}).getAttribute('href'))!,page.url()).href;
  const guest=await browser.newContext();const viewer=await guest.newPage();await viewer.goto(link);
  await viewer.getByRole('button',{name:/View brief/}).filter({has:viewer.getByRole('heading',{name:'Maya'})}).click();
  await expect(viewer.getByText('Maya’s workspace',{exact:true})).toBeVisible();
  await expect(viewer.getByLabel('Assign task to')).toHaveCount(0);
  expect((await guest.request.get(base)).status()).toBe(401);
  await guest.close();
 });
}
