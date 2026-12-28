import { expect, test } from '@playwright/test';

// What a project with nothing in it yet says to begin with, on a screen it does not fit:
// its first line and its last can both be read, and the box under it is not written over.

const NAME = 'e2e start screen';
let id = '';
test.beforeEach(async ({ request }) => {
  const made = await request.post('/api/projects', { data: { name: NAME, description: '' } });
  id = (await made.json()).id;
});
test.afterEach(async ({ request }) => {
  await request.delete(`/api/projects/${id}`, { data: { confirm: NAME } });
});

for (const [language, width, height] of [
  ['ko', 390, 700],
  ['en', 390, 700],
  ['ja', 390, 700],
  ['ko', 1440, 460],
] as const) {
  test(`its first and last lines are reached at ${width}x${height} in ${language}`, async ({
    page,
  }) => {
    await page.addInitScript((l) => localStorage.setItem('knoria.language', l), language);
    // Its lines rise into place: where they stand is what is measured.
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await page.setViewportSize({ width, height });
    await page.goto(`/projects/${id}`);
    await expect(page.locator('html')).toHaveAttribute('lang', language);
    await expect(page.locator('.start-path li')).toHaveCount(3);
    const at = (end: boolean) =>
      page.locator('.question-welcome').evaluate((node, end) => {
        node.scrollTop = end ? node.scrollHeight : 0;
        const box = node.getBoundingClientRect();
        const first = node.querySelector('h1')!.getBoundingClientRect();
        const last = [...node.querySelectorAll('.start-path li')].at(-1)!.getBoundingClientRect();
        return {
          overflows: node.scrollHeight > node.clientHeight,
          above: first.top - box.top,
          below: box.bottom - last.bottom,
          composer:
            document.querySelector('.question-compose-area')!.getBoundingClientRect().top -
            box.bottom,
        };
      }, end);
    const top = await at(false);
    expect(top.overflows).toBe(true);
    expect(top.above).toBeGreaterThanOrEqual(0);
    expect(top.composer).toBeGreaterThanOrEqual(0);
    // The last line clears the 22 px over which the rest fades out.
    expect((await at(true)).below).toBeGreaterThanOrEqual(22);
  });
}
