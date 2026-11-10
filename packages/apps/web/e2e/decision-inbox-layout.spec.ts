import { expect, test } from '@playwright/test';
import { routeDecisions, showcase } from './showcase';

for (const count of [1, 6]) {
  test(`priority summary opens all ${count} decisions in a popup of one size that fits the window`, async ({
    page,
    request,
  }) => {
    const name = `Decision popup ${count}`;
    const { id } = await (await request.post('/api/projects', { data: { name } })).json();
    try {
      await page.setViewportSize({ width: 1440, height: 1000 });
      await showcase(page, id, { review: true });
      await routeDecisions(
        page,
        id,
        Array.from({ length: count }, (_, index) => ({
          id: `choice-${index}`,
          title: `Decision ${index + 1}`,
          reason: 'Compare the available source criteria.',
          members: [],
          kind: 'proposals',
          priority: 1,
        })),
      );
      await page.goto(`/projects/${id}`);
      const card = page.getByRole('region', { name: '확인할 것' });
      await expect(page.locator('.deck-check')).toHaveCount(1);
      await expect(card.getByText('Decision 1', { exact: true })).toHaveCount(0);
      await card.getByRole('button', { name: new RegExp(`^우선 결정.*${count}`) }).click();
      const dialog = page.getByRole('dialog', { name: '전체 결정' });
      await expect(dialog.getByText(`독립 결정 ${count}건`)).toBeVisible();
      const list = dialog.getByRole('navigation', { name: '결정 목록' });
      await expect(list.getByRole('button')).toHaveCount(count);
      await list.getByRole('button').last().click();
      await expect(dialog.getByRole('article').getByRole('heading')).toHaveText(
        `Decision ${count}`,
      );
      // One size whatever the count (decision-inbox.css: 820px, less in a shorter window):
      // the list and the open decision scroll inside it, the dialog never grows or jumps.
      expect((await dialog.boundingBox())!.height).toBe(820);
      await page.setViewportSize({ width: 1440, height: 700 });
      expect((await dialog.boundingBox())!.height).toBe(700 - 48);
      await page.setViewportSize({ width: 1440, height: 1000 });
      await page.screenshot({ path: `/tmp/knoria-decisions-${count}.png` });
      await page.setViewportSize({ width: 390, height: 844 });
      await expect(dialog.getByRole('button', { name: '변경 내용과 영향 검토' })).toBeVisible();
      expect(await dialog.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
    } finally {
      await request.delete(`/api/projects/${id}`, { data: { confirm: name } });
    }
  });
}

test('the desktop deck scrolls by itself and the conversation stays available', async ({
  page,
  request,
}) => {
  const name = 'Page-scrolling deck';
  const { id } = await (await request.post('/api/projects', { data: { name } })).json();
  try {
    // A window too short for the deck. 640 px was until cf10cdfbe tightened short desktop
    // windows (deck.css, height < 800px) so that all four cards fit there: no scroll.
    await page.setViewportSize({ width: 1440, height: 480 });
    await showcase(page, id, { review: true });
    await page.goto(`/projects/${id}`);
    const deck = page.locator('.knowledge-deck');
    await expect(deck.getByRole('button', { name: '지식의 흐름', exact: true })).toBeVisible();
    // Since the sidebar workspace (9373fc0c5) the deck is its own scrolling column; the page
    // itself stays put so the conversation and its composer never move.
    expect(await deck.evaluate((el) => getComputedStyle(el).overflowY)).toBe('auto');
    expect(await deck.evaluate((el) => el.scrollHeight - el.clientHeight)).toBeGreaterThan(1);
    const last = deck.getByRole('button', { name: '지식의 흐름', exact: true });
    await last.scrollIntoViewIfNeeded();
    await expect(last).toBeInViewport();
    expect(await deck.evaluate((el) => el.scrollTop)).toBeGreaterThan(0);
    expect(await page.evaluate(() => scrollY)).toBe(0);
    await expect(page.getByRole('textbox', { name: '질문', exact: true })).toBeInViewport();
    await page.screenshot({ path: '/tmp/knoria-deck-page-scroll.png' });
  } finally {
    await request.delete(`/api/projects/${id}`, { data: { confirm: name } });
  }
});
