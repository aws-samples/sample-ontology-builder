import { expect, test } from '@playwright/test';
import { showcase } from './showcase';

for (const first of ['history', 'review'] as const) {
  test(`core panels arrive together while secondary reads wait, ${first} header read first`, async ({
    page,
    request,
  }) => {
    const name = `Coordinated header ${first}`;
    const { id } = await (await request.post('/api/projects', { data: { name } })).json();
    const gate = () => {
      let release = () => {};
      const pending = new Promise<void>((resolve) => {
        release = resolve;
      });
      return { pending, release };
    };
    const core = gate();
    const secondary = gate();
    const history = gate();
    const review = gate();
    try {
      await page.setViewportSize({ width: 1440, height: 1000 });
      await page.route('**/config.json', (route) =>
        route.fulfill({ json: { auth: 'dev', realtime: false } }),
      );
      await showcase(page, id, { review: true });
      await page.route(`**/api/projects/${id}/knowledge/pages`, async (route) => {
        await core.pending;
        await route.fallback();
      });
      await page.route(`**/api/projects/${id}/**`, async (route) => {
        const path = new URL(route.request().url()).pathname;
        if (
          /(knowledge\/(decisions|versions|changes|recent)|fallthroughs|documents|document-collections|web-sources)$/.test(
            path,
          )
        )
          await secondary.pending;
        await route.fallback();
      });
      await page.route(`**/api/projects/${id}/knowledge/review/settings`, async (route) => {
        await review.pending;
        await route.fulfill({ json: { enabled: true, mode: 'review', manual_review: true } });
      });
      await page.route(`**/api/projects/${id}/chat/conversations`, async (route) => {
        await history.pending;
        await route.fulfill({
          json: {
            conversations: [
              {
                id: 'c1',
                title: '처음부터 표시할 대화 제목',
                created_at: '2026-10-01T00:00:00Z',
                updated_at: '2026-10-01T00:00:00Z',
              },
            ],
          },
        });
      });
      await page.goto(`/projects/${id}?conversation=c1`);
      const deck = page.locator('.knowledge-deck');
      const slot = page.locator('.header-slot');
      await expect(deck).toBeEmpty();
      await expect(page.locator('.glass-workspace')).toHaveAttribute('data-arriving', 'true');
      await expect(slot).toHaveCSS('visibility', 'hidden');
      // The whole supplementary set is still blocked; core knowledge is enough to enter.
      core.release();
      await expect(page.locator('.glass-workspace')).not.toHaveAttribute('data-arriving', 'true');
      await expect(page.getByLabel('질문', { exact: true })).toBeEnabled();
      await expect(deck.locator('.deck-figures')).toBeVisible();
      await expect(deck.locator('.graph-glance')).toHaveAttribute('data-laid', '');
      await expect(page.getByText('지식 요약을 불러오는 중', { exact: true })).toHaveCount(0);
      const graph = await deck.locator('.graph-glance').elementHandle();
      secondary.release();
      (first === 'history' ? history : review).release();
      await expect(
        page.locator(`[data-header-control='${first === 'history' ? 'conversation' : 'review'}']`),
      ).toHaveAttribute('data-ready');
      await expect(slot).toHaveCSS('visibility', 'hidden');
      (first === 'history' ? review : history).release();
      await expect(slot).toHaveCSS('opacity', '1');
      await expect(slot).toHaveCSS('visibility', 'visible');
      await expect(page.getByRole('button', { name: '대화 이력', exact: true })).toHaveAttribute(
        'title',
        '대화 이력: 처음부터 표시할 대화 제목',
      );
      const boxes = await Promise.all(
        [
          '.header-slot .conversation-header-actions',
          '.header-review-button',
          '.language-menu',
          '.account-menu',
        ].map((selector) => page.locator(selector).boundingBox()),
      );
      expect(boxes.every((box, index) => index === 0 || box!.x > boxes[index - 1]!.x)).toBe(true);
      expect(await graph!.evaluate((node) => node.isConnected)).toBe(true);
      // The revealed controls remain usable, including the history popover.
      await page.getByRole('button', { name: '대화 이력', exact: true }).click();
      await expect(page.getByRole('dialog', { name: '대화 이력' })).toBeVisible();
      await page.keyboard.press('Escape');
      await page.setViewportSize({ width: 390, height: 844 });
      await expect(page.getByRole('button', { name: '지식 검토함', exact: true })).toBeInViewport();
      await expect(page.getByLabel('화면 언어', { exact: true })).toBeInViewport();
    } finally {
      core.release();
      secondary.release();
      history.release();
      review.release();
      await request.delete(`/api/projects/${id}`, { data: { confirm: name } });
    }
  });
}
