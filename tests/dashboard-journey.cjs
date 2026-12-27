// Full offline exercise against the same UI and controller used by a real team.
module.exports = {
  dependency: '**/api/refresh',
  async ready(page, expect) {
    await expect(page.locator('#people article')).toHaveCount(4);
  },
  async success(page, expect) {
    const title = 'Check ' + Date.now();
    await page.getByRole('button', {name:'New task'}).click();
    await page.getByLabel('Task title').fill(title);
    await page.getByRole('button', {name:'Create task'}).click();
    const task = page.locator('.task').filter({hasText:title});
    await expect(task).toBeVisible();
    await expect(task.locator('select')).not.toHaveValue('');
    await task.locator('select').selectOption('alex');
    await expect(task.locator('select')).toBeEnabled();
    await expect(task.locator('select')).toHaveValue('alex');
    await page.getByRole('button', {name:'My quotas'}).click();
    await page.getByLabel('Manual reading').selectOption('Grok');
    await page.getByLabel('Remaining (%)').fill('65');
    await page.getByRole('button',{name:'Save changes'}).click();
    await expect(page.locator('.metric').filter({hasText:'Grok'})).toContainText('65%');
    await task.locator('.done').click();
    await page.getByRole('button',{name:'Close issue'}).click();
    await expect(task).toHaveCount(0);
    await page.getByRole('button', {name:'New task'}).click();
    await page.getByLabel('Task title').fill('Automate '+title);
    await page.getByLabel('Assign to').selectOption(':laptop');
    await page.getByRole('button', {name:'Create task'}).click();
    const job = page.locator('.task').filter({hasText:'Automate '+title});
    await expect(job).toContainText('Worker · queued');
    await expect(job.locator('select')).toHaveCount(0);
    await page.locator('#run').click();
    await page.getByRole('button',{name:'Run now'}).click();
    await expect(page.locator('.run').first()).toContainText('Queued');
  },
  async unavailable(page, expect) {
    await page.locator('#refresh').click();
    await expect(page.locator('#message')).toContainText('Could not sync');
    await expect(page.locator('#people article')).toHaveCount(4);
  },
  async recover(page, expect) {
    await page.locator('#refresh').click();
    await expect(page.locator('#message')).toBeHidden();
  }
};
