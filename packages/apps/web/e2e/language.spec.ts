import { expect, test } from '@playwright/test';

// Korean comes with the page; Japanese and English are fetched when chosen, and a choice
// kept from before opens the page in that language from the first paint.
test('another language is fetched when chosen, and kept for the next visit', async ({ page }) => {
  const fetched: string[] = [];
  page.on('request', (r) => {
    const m = r.url().match(/\/locales\/(en|ja)\//) ?? r.url().match(/assets\/(common|project)-/);
    if (m) fetched.push(r.url());
  });
  await page.addInitScript(() => {
    // Korean the first time only: a reload keeps what was chosen.
    if (!localStorage.getItem('knoria.language')) localStorage.setItem('knoria.language', 'ko');
  });
  await page.goto('/');
  await expect(page.getByRole('button', { name: '첫 프로젝트 만들기' })).toBeVisible();
  const before = fetched.length;
  await page.getByRole('combobox', { name: '화면 언어' }).selectOption('en');
  await expect(page.getByRole('button', { name: 'Create your first project' })).toBeVisible();
  expect(fetched.length).toBeGreaterThan(before);
  await page.reload();
  await expect(page.getByRole('button', { name: 'Create your first project' })).toBeVisible();
  await page.getByRole('combobox', { name: 'Display language' }).selectOption('ja');
  await expect(page.locator('html')).toHaveAttribute('lang', 'ja');
});

for (const language of ['ko', 'en', 'ja'])
  test(`in ${language} the first page of someone without a project fits a phone`, async ({
    page,
  }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.addInitScript((value) => localStorage.setItem('knoria.language', value), language);
    await page.goto('/');
    const title = page.locator('.welcome-title');
    await expect(title).toBeVisible();
    const box = (await title.boundingBox())!;
    expect(box.x).toBeGreaterThanOrEqual(0);
    expect(box.x + box.width).toBeLessThanOrEqual(390);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
  });
