import { expect, test, type Page } from '@playwright/test';
import { showcase } from './showcase';

// The box a question is written in shows the whole of what stands in it, its hint or the
// words written, at any width: it is as tall as they are, up to a few lines.

const NAME = 'e2e composer';
let id = '';
test.beforeEach(async ({ request }) => {
  const made = await request.post('/api/projects', { data: { name: NAME, description: '' } });
  id = (await made.json()).id;
});
test.afterEach(async ({ request }) => {
  await request.delete(`/api/projects/${id}`, { data: { confirm: NAME } });
});

/** How much of what stands in the box its own height leaves out of sight. */
const hidden = (page: Page) =>
  page.locator('#question').evaluate((node) => {
    const box = node as HTMLTextAreaElement;
    const { font, lineHeight, wordBreak } = getComputedStyle(box);
    const words = document.createElement('div');
    words.textContent = box.value || box.placeholder;
    Object.assign(words.style, {
      position: 'absolute',
      width: `${box.clientWidth}px`,
      font,
      lineHeight,
      wordBreak,
      overflowWrap: 'break-word',
      whiteSpace: 'pre-wrap',
    });
    document.body.append(words);
    const needed = words.getBoundingClientRect().height;
    words.remove();
    return Math.max(0, needed - box.clientHeight);
  });

for (const language of ['ko', 'en', 'ja']) {
  test(`its hint is read whole on a narrow screen in ${language}`, async ({ page }) => {
    await page.addInitScript((l) => localStorage.setItem('knoria.language', l), language);
    await page.setViewportSize({ width: 390, height: 844 });
    // Nothing is known yet, so the hint says when a question can be asked.
    await page.goto(`/projects/${id}`);
    await expect(page.locator('html')).toHaveAttribute('lang', language);
    await expect(page.locator('.start-path')).toBeVisible();
    await expect(page.locator('#question')).toBeDisabled();
    expect(await hidden(page)).toBe(0);
    await page.setViewportSize({ width: 280, height: 844 });
    expect(await hidden(page)).toBe(0);
  });
}

test('it is as tall as its words, whatever the width, and scrolls past a few lines', async ({
  page,
}) => {
  await showcase(page, id);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(`/projects/${id}`);
  const box = page.locator('#question');
  await expect(box).toBeEnabled();
  const empty = (await box.boundingBox())!.height;
  await box.fill('8월 매장별 매출과 전월 대비 증감을 보여주고 가장 많이 줄어든 매장도 알려줘');
  expect((await box.boundingBox())!.height).toBeCloseTo(empty, 1);
  // The same words take more lines when the window narrows, with nothing typed.
  await page.setViewportSize({ width: 390, height: 844 });
  await expect.poll(async () => (await box.boundingBox())!.height).toBeGreaterThan(empty);
  expect(await hidden(page)).toBe(0);
  await box.fill(Array.from({ length: 12 }, (_, line) => `줄 ${line + 1}`).join('\n'));
  const full = (await box.boundingBox())!.height;
  expect(full).toBeCloseTo(144, 1);
  expect(await box.evaluate((node) => node.scrollHeight)).toBeGreaterThan(full);
  await box.fill('');
  expect((await box.boundingBox())!.height).toBeCloseTo(empty, 1);
});
