import { expect, test, type Locator } from '@playwright/test';
import { openKnowledgeReview } from './conversation-navigation';
import { showcase } from './showcase';

const NAME = 'e2e window insets';
let id = '';

test.beforeEach(async ({ page, request }) => {
  const made = await request.post('/api/projects', { data: { name: NAME, description: '' } });
  id = (await made.json()).id;
  await showcase(page, id, { review: true });
});
test.afterEach(async ({ request }) => {
  await request.delete(`/api/projects/${id}`, { data: { confirm: NAME } });
});

/** Where its words begin, not its box. */
const start = (words: Locator) =>
  words.evaluate((element) => {
    const range = document.createRange();
    range.selectNodeContents(element);
    return range.getBoundingClientRect().left;
  });

for (const width of [1440, 390])
  test(`at ${width}px a window's title begins where the words under it do`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    const aligned = async (window: Locator, words: Locator, name: string) => {
      await expect(words).toBeVisible();
      const step =
        (await start(window.locator(':scope > .dialog-header h2'))) - (await start(words));
      expect(Math.abs(step), name).toBeLessThanOrEqual(1);
    };

    await page.goto(`/projects/${id}`);
    const review = await openKnowledgeReview(page);
    await aligned(review, review.getByText(/^변경 제안과 정의 충돌을/), 'review');

    await page.goto(`/projects/${id}?open=documents`);
    await page
      .locator('.sources-modal[open]')
      .getByRole('button', { name: '문서 추가' })
      .first()
      .click();
    const add = page.getByRole('dialog', { name: '문서 추가' });
    await aligned(add, add.locator('.document-add-body > p'), 'document add');
  });
