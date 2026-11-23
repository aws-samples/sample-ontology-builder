import { expect, test } from '@playwright/test';
import { showcase } from './showcase';

// A concept defined in one sentence, in a browser over the made-up shop: the sentence
// drafted (the model's reading stood in for), drawn as a tree, its name kept, and added
// to the draft; the concepts list holding it beside the analysis's concepts.

const NAME = 'e2e concept define';
let id = '';
test.beforeEach(async ({ page, request }) => {
  const made = await request.post('/api/projects', { data: { name: NAME, description: '' } });
  id = (await made.json()).id;
  await showcase(page, id);
  await page.route(`**/api/projects/${id}/knowledge/definitions/draft`, async (route) => {
    // A moment of reading, as the model takes.
    await new Promise((done) => setTimeout(done, 400));
    await route.fulfill({
      json: {
        name: '골드 고객',
        meaning: '골드 고객은 등급이 gold이고 최근 90일 안에 주문한 고객',
        structure: {
          table: 'shop.customers',
          conditions: [{ table: 'shop.customers', column: 'tier', op: '=', value: 'gold' }],
          related_rows: [
            {
              table: 'shop.orders',
              conditions: [],
              within_days: 90,
              time_column: 'day',
            },
          ],
          unmapped: ['매장 근처에 사는'],
        },
        refers: [{ table: 'shop.customers', column: 'tier', values: ['gold'] }],
        parent: { kind: 'table', id: 'shop.customers', label: 'Customers' },
        mapped: false,
      },
    });
  });
});
test.afterEach(async ({ request }) => {
  const gone = await request.delete(`/api/projects/${id}`, { data: { confirm: NAME } });
  expect(gone.ok()).toBe(true);
});

for (const width of [1440, 390]) {
  test(`a sentence becomes a drawn definition and goes into the draft at ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.goto(`/projects/${id}?open=knowledge`);
    const graph = page.getByRole('dialog', { name: '지식 그래프' });
    await graph.getByRole('button', { name: /^개념 \d+/ }).click();
    // The person's concept is one of the concepts, drawn under them.
    const defined = page.locator('.item-group.definitions');
    await expect(defined.getByRole('heading', { name: /정의한 개념/ })).toBeVisible();
    await expect(defined.getByText('VIP', { exact: true })).toBeVisible();
    await page.getByRole('button', { name: '개념 정의' }).click();
    const dialog = page.getByRole('dialog', { name: '개념 정의' });
    await dialog
      .getByLabel('정의 문장')
      .fill('골드 고객은 등급이 gold이고 최근 90일 안에 주문한 고객');
    await dialog.getByRole('button', { name: '정리하기' }).click();
    await expect(dialog.getByRole('status')).toBeVisible();
    const tree = dialog.getByLabel('골드 고객의 정의');
    await expect(tree).toBeVisible();
    await expect(tree.locator('li')).toHaveCount(3);
    // Every condition, rows required too, is counted as defined (core.query.defined_concepts).
    await expect(tree.locator('li[data-state="applied"]').first()).toContainText('gold');
    await expect(tree.locator('li[data-state="applied"]').nth(1)).toContainText('90');
    await expect(tree.locator('li[data-state="unknown"]')).toContainText('매장 근처');
    // Settled (its motion run out) before it is shot.
    await tree.evaluate((el) =>
      Promise.all(
        el
          .getAnimations({ subtree: true })
          .filter((a) => a.effect?.getComputedTiming().iterations !== Infinity)
          .map((a) => a.finished),
      ),
    );
    await page.waitForTimeout(600);
    expect(await dialog.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
    await page.screenshot({ path: `../../../docs/local/ui-review/concept-define-${width}.png` });
    await dialog.getByRole('button', { name: '변경에 담기' }).click();
    await expect(dialog).toBeHidden();
    await expect(page.getByText(/변경 1/).first()).toBeVisible();
  });
}
