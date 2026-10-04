import { readFileSync } from 'node:fs';
import { expect, test } from '@playwright/test';
import { showcase } from './showcase';

// The knowledge as a model, over the made-up shop: turned on beside the map, flown
// between its four arrangements, a table pressed opened on the right. DIORAMA_SHOTS=dir
// keeps a picture of each arrangement there; DIORAMA_SNAPSHOT=file.json shows that
// knowledge instead of the shop's (a local look, never committed).

const NAME = 'e2e diorama';
let id = '';
test.beforeEach(async ({ page, request }) => {
  const made = await request.post('/api/projects', { data: { name: NAME, description: '' } });
  id = (await made.json()).id;
  await showcase(page, id);
  const other = process.env.DIORAMA_SNAPSHOT;
  if (other) {
    const snapshot = JSON.parse(readFileSync(other, 'utf8'));
    await page.route(`**/api/projects/${id}/knowledge`, (r) =>
      r.fulfill({
        json: {
          version: {
            version: snapshot.version ?? 1,
            created_at: snapshot.created_at,
            applied: 'automatic',
            status: 'active',
            tables: snapshot.tables.length,
            valid_metrics: 0,
          },
          snapshot,
        },
      }),
    );
  }
});
test.afterEach(async ({ request }) => {
  const gone = await request.delete(`/api/projects/${id}`, { data: { confirm: NAME } });
  expect(gone.ok()).toBe(true);
});

test('the knowledge turns into a model and back, each arrangement its own', async ({ page }) => {
  test.setTimeout(90_000);
  await page.setViewportSize({ width: 1600, height: 1000 });
  await page.goto(`/projects/${id}`);
  await page.getByRole('button', { name: '지식 그래프 보기', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: '지식 그래프' });
  await dialog.getByRole('button', { name: '모형으로 보기' }).click();
  const modes = dialog.getByRole('navigation', { name: '모형 보기 방식' });
  // three.js arrives in its own chunk the first time: room for it on a loaded machine.
  await expect(modes).toBeVisible({ timeout: 20_000 });
  const shots = process.env.DIORAMA_SHOTS;
  const names = ['데이터 모형', '관계 투시', '개념 분해', '구성 인벤토리'];
  await page.waitForTimeout(2200);
  for (const [n, name] of names.entries()) {
    const button = modes.getByRole('button', { name: new RegExp(name) });
    await button.click();
    await expect(button).toHaveAttribute('aria-pressed', 'true');
    if (shots) {
      await page.waitForTimeout(500);
      await dialog.screenshot({ path: `${shots}/${n + 1}-${name}-mid.png` });
    }
    await page.waitForTimeout(2400);
    if (shots) await dialog.screenshot({ path: `${shots}/${n + 1}-${name}.png` });
  }
  await dialog.getByRole('button', { name: '지도로 보기' }).click();
  await expect(modes).toBeHidden();
});
