import { expect, test, type Page } from '@playwright/test';
import { knowledgeDeck, openKnowledgeReview } from './conversation-navigation';
import { showcase } from './showcase';

const NAME = 'e2e review workspace layout';
let id = '';

test.beforeEach(async ({ page, request }) => {
  const made = await request.post('/api/projects', { data: { name: NAME, description: '' } });
  id = (await made.json()).id;
  await showcase(page, id, { review: true });
  const review = `**/api/projects/${id}/knowledge/review`;
  await page.route(`${review}/settings`, (route) =>
    route.fulfill({ json: { enabled: true, mode: 'manage', manual_review: true } }),
  );
  await page.route(`${review}/cases?**`, (route) =>
    route.fulfill({ json: { items: [], next: null } }),
  );
});
test.afterEach(async ({ request }) => {
  await request.delete(`/api/projects/${id}`, { data: { confirm: NAME } });
});

/** Where the words of each element start, not its box: what the eye lines up. */
const starts = (page: Page, selector: string) =>
  page.locator(selector).evaluateAll((elements) =>
    elements.map((element) => {
      const range = document.createRange();
      range.selectNodeContents(
        [...element.childNodes].find(
          (node) => node.nodeType === Node.TEXT_NODE && node.textContent?.trim(),
        )!,
      );
      return Math.round(range.getBoundingClientRect().left);
    }),
  );

test('every review tool is one row alike, its words on one line with the others', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(`/projects/${id}`);
  const review = await openKnowledgeReview(page);
  await review.locator('summary').filter({ hasText: '검토 도구' }).click();
  await expect(review.getByRole('button', { name: '평가·자동화·에셋' })).toBeVisible();
  const lefts = await starts(page, '.review-workspace-tools-menu > button');
  expect(lefts.length).toBeGreaterThan(3);
  expect(new Set(lefts).size).toBe(1);
});

for (const [language, rows] of [
  ['ko', 1],
  ['ja', 1],
  ['en', 2],
] as const)
  test(`on a phone the review tabs take ${rows} row${rows > 1 ? 's' : ''} in ${language}, the tools beside them`, async ({
    page,
  }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.addInitScript((value) => localStorage.setItem('knoria.language', value), language);
    await page.goto(`/projects/${id}`);
    await (await knowledgeDeck(page)).locator('.deck-review').click();
    const tabs = page.locator('.review-workspace-tabs [role="tab"]');
    await expect(tabs).toHaveCount(4);
    const boxes = await tabs.evaluateAll((all) =>
      all.map((tab) => {
        const box = tab.getBoundingClientRect();
        return { top: box.top, right: box.right, cut: tab.scrollWidth - tab.clientWidth };
      }),
    );
    expect(new Set(boxes.map((box) => box.top)).size).toBe(rows);
    expect(boxes.filter((box) => box.cut > 0)).toEqual([]);
    const tools = (await page.locator('.review-workspace-tools summary').boundingBox())!;
    expect(tools.y).toBe(boxes[0].top);
    expect(tools.width).toBeGreaterThanOrEqual(36);
    expect(Math.max(...boxes.map((box) => box.right))).toBeLessThanOrEqual(tools.x);
  });
