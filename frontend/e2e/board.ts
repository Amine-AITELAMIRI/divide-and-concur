import {expect,type Page} from '@playwright/test';
export async function openAllocationEditor(page:Page){
 if(await page.getByRole('button',{name:'Close management',exact:true}).isVisible())return;
 await page.locator('.board-task').first().getByRole('button').click();
 await page.getByRole('button',{name:'View instructions',exact:true}).click();
 await page.getByRole('button',{name:'Edit allocation',exact:true}).click();
 await expect(page.getByRole('button',{name:'Close management',exact:true})).toBeVisible();
}
