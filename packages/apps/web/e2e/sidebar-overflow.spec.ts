import { knowledgeDeck } from './conversation-navigation';
import { expect, test } from '@playwright/test';
import { showcase } from './showcase';

// The project page's knowledge deck in every language the UI speaks: its cards fit the
// column the page gives it, whatever a language's labels are, and nothing scrolls sideways.

const NAME = 'e2e sidebar overflow';
let id = '';
test.beforeEach(async ({ page, request }) => {
  const made = await request.post('/api/projects', { data: { name: NAME, description: '' } });
  id = (await made.json()).id;
  // Something to check, so that card is drawn with its rows.
  await showcase(page, id, { review: true });
});
test.afterEach(async ({ request }) => {
  const gone = await request.delete(`/api/projects/${id}`, { data: { confirm: NAME } });
  expect(gone.ok()).toBe(true);
});

const shot = process.env.KNORIA_SIDEBAR_SHOTS;

for (const [width, height] of [
  [1440, 900],
  [1280, 720],
  [390, 844],
]) {
  test(`a read failure keeps the workspace and composer inside ${width}x${height}`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height });
    let failed = true;
    await page.route(`**/api/projects/${id}/knowledge/changes**`, (route) =>
      failed
        ? route.fulfill({ status: 503, json: { detail: 'Temporary read failure' } })
        : route.fallback(),
    );
    await page.goto(`/projects/${id}`);
    const notice = page.locator('.project-load-error');
    await expect(notice).toBeVisible();
    const fits = async () => {
      const geometry = await page.evaluate(() => ({
        height: document.documentElement.scrollHeight,
        width: document.documentElement.scrollWidth,
        viewportHeight: innerHeight,
        viewportWidth: innerWidth,
        composerBottom: document.querySelector('.question-composer')!.getBoundingClientRect()
          .bottom,
      }));
      expect(geometry.height).toBeLessThanOrEqual(geometry.viewportHeight);
      expect(geometry.width).toBeLessThanOrEqual(geometry.viewportWidth);
      expect(geometry.composerBottom).toBeLessThanOrEqual(geometry.viewportHeight);
    };
    await fits();
    failed = false;
    await notice.getByRole('button').click();
    await expect(notice).not.toBeVisible();
    await fits();
  });
}

for (const language of ['ko', 'en', 'ja']) {
  for (const width of [1440, 1280, 1024, 390]) {
    test(`the knowledge deck does not scroll sideways in ${language} at ${width}px`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: 900 });
      await page.addInitScript((l) => localStorage.setItem('knoria.language', l), language);
      await page.goto(`/projects/${id}`);
      // The deck lives in the conversation sidebar, its drawer on a narrow screen; every
      // card is drawn: the knowledge with its figures and review inbox, and the sources.
      const deck = await knowledgeDeck(page);
      await expect(deck.locator('.deck-figures')).toBeVisible();
      await expect(deck.locator('.deck-review')).toBeVisible();
      await expect(deck.locator('.deck-sources')).toBeVisible();
      await expect(page.locator('html')).toHaveAttribute('lang', language);
      if (shot) {
        await page.screenshot({
          path: `../../../docs/local/ui-review/en-sidebar/${shot}-${language}-${width}.png`,
        });
      }
      // What sticks out past the deck, named so a failure says where.
      const outside = await deck.evaluate((el) => {
        const right = el.getBoundingClientRect().right;
        return [...el.querySelectorAll('*')]
          .filter((c) => c.getBoundingClientRect().right > right + 0.5)
          .map((c) => `${c.tagName.toLowerCase()}.${c.className}`);
      });
      expect(outside).toEqual([]);
      expect(await deck.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
      expect(
        await page.evaluate(
          () => document.documentElement.scrollWidth <= document.documentElement.clientWidth,
        ),
      ).toBe(true);
    });
  }
}
