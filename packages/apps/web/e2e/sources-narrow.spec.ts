import { expect, test, type Locator } from '@playwright/test';
import { showcase } from './showcase';

const NAME = 'e2e sources on a phone';
let id = '';

test.beforeEach(async ({ page, request }) => {
  const made = await request.post('/api/projects', { data: { name: NAME, description: '' } });
  id = (await made.json()).id;
  await showcase(page, id, {});
  await page.setViewportSize({ width: 390, height: 844 });
});
test.afterEach(async ({ request }) => {
  await request.delete(`/api/projects/${id}`, { data: { confirm: NAME } });
});

test('a connected database keeps its buttons inside the window', async ({ page }) => {
  await page.goto(`/projects/${id}?open=databases`);
  const dialog = page.locator('.sources-modal[open]');
  const row = dialog.locator('.database-row').first();
  await expect(row).toBeVisible();
  const frame = (await dialog.boundingBox())!;
  const card = (await row.boundingBox())!;
  expect(card.x + card.width).toBeLessThanOrEqual(frame.x + frame.width);
  for (const button of await dialog.getByRole('button').all()) {
    const box = (await button.boundingBox())!;
    expect(box.x + box.width, await button.innerText()).toBeLessThanOrEqual(frame.x + frame.width);
  }
  // The name is read whole; the ways into it stand below it.
  const name = row.locator('strong');
  expect(await name.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(0);
  expect((await row.getByRole('button').first().boundingBox())!.y).toBeGreaterThan(
    (await name.boundingBox())!.y,
  );
});

test('what a source is reads in lines, not in a column of words beside its tabs', async ({
  page,
}) => {
  await page.goto(`/projects/${id}?open=databases`);
  await page.locator('.database-row-actions .button').first().click();
  const said = page.locator('.source-header .source-meta');
  await expect(said).toBeVisible();
  const box = (await said.boundingBox())!;
  expect(box.width).toBeGreaterThan(260);
  expect(box.height).toBeLessThan(60);
});

/** Controls whose words take a second line, or that stand outside the window they are in. */
const askew = (controls: Locator) =>
  controls.evaluateAll((all) =>
    all
      .filter((control) => {
        const range = document.createRange();
        range.selectNodeContents(control);
        const words = [...range.getClientRects()].filter((r) => r.width > 0);
        const window = control.closest('dialog')!.getBoundingClientRect();
        return (
          Math.max(...words.map((r) => r.top)) >= Math.min(...words.map((r) => r.bottom)) ||
          control.getBoundingClientRect().right > window.right
        );
      })
      .map((control) => control.textContent),
  );

for (const language of ['ko', 'en', 'ja'])
  test(`in ${language} the tabs of a table and of a metric are whole words inside the window`, async ({
    page,
  }) => {
    await page.addInitScript((value) => localStorage.setItem('knoria.language', value), language);
    await page.goto(`/projects/${id}?open=databases&source=s1`);
    const dialog = page.locator('.sources-modal[open]');
    await dialog.locator('.source-tabs').first().getByRole('tab').nth(2).click();
    const table = dialog.locator('.explorer-tabs').getByRole('tab');
    await expect(table.first()).toBeVisible();
    expect(await askew(table)).toEqual([]);

    await page.goto(`/projects/${id}?open=knowledge`);
    await page.locator('.knowledge-summary button').nth(2).click();
    const detail = page.locator('.knowledge-inspector');
    await detail.locator('li button').filter({ hasText: 'Revenue' }).first().click();
    const tabs = detail.locator('.inspector-tabs').getByRole('tab');
    await expect(tabs.first()).toBeVisible();
    expect(await askew(tabs)).toEqual([]);
    expect(await askew(detail.locator('.edit-button'))).toEqual([]);
  });
