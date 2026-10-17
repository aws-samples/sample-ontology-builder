import { expect, test } from '@playwright/test';

test('an empty knowledge card stays settled through resize and returning to the window', async ({
  page,
  request,
}) => {
  const name = 'Empty knowledge card stability';
  const { id } = await (await request.post('/api/projects', { data: { name } })).json();
  let reads = 0;
  try {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.route(`**/api/projects/${id}/knowledge/pages*`, async (route) => {
      reads++;
      await new Promise((done) => setTimeout(done, 120));
      await route.fulfill({ status: 404, json: { detail: 'No knowledge yet' } });
    });
    await page.goto(`/projects/${id}`);
    const card = page.getByRole('button', { name: '지식 그래프 보기', exact: true });
    await expect(card).toContainText('분석이 끝나면 지식 그래프가 여기에 나타납니다.');
    await expect(card).not.toHaveAttribute('aria-busy', 'true');
    await page.evaluate(() => {
      const card = document.querySelector('.knowledge-deck .drill-card')!;
      document.documentElement.dataset.loadingFlashes = '0';
      new MutationObserver(() => {
        if (card.querySelector('.deck-loading')) {
          document.documentElement.dataset.loadingFlashes = String(
            Number(document.documentElement.dataset.loadingFlashes) + 1,
          );
        }
      }).observe(card, { childList: true, subtree: true, attributes: true });
    });
    for (const width of [1180, 1600, 1440]) {
      await page.setViewportSize({ width, height: 1000 });
      await page.evaluate(() => {
        Object.defineProperty(document, 'visibilityState', { configurable: true, value: 'hidden' });
        document.dispatchEvent(new Event('visibilitychange'));
        Object.defineProperty(document, 'visibilityState', {
          configurable: true,
          value: 'visible',
        });
        document.dispatchEvent(new Event('visibilitychange'));
      });
      await page.waitForTimeout(180);
      await expect(card).not.toHaveAttribute('aria-busy', 'true');
    }
    expect(await page.evaluate(() => document.documentElement.dataset.loadingFlashes)).toBe('0');
    expect(reads).toBe(1);
  } finally {
    await request.delete(`/api/projects/${id}`, { data: { confirm: name } });
  }
});

test('initial loading has the same compact footprint without touching the card', async ({
  page,
  request,
}) => {
  const name = 'Compact knowledge loading';
  const { id } = await (await request.post('/api/projects', { data: { name } })).json();
  let release!: () => void;
  const held = new Promise<void>((resolve) => {
    release = resolve;
  });
  try {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.route(`**/api/projects/${id}/knowledge/pages*`, async (route) => {
      await held;
      await route.fulfill({ status: 404, json: { detail: 'No knowledge yet' } });
    });
    await page.goto(`/projects/${id}`);
    await page.mouse.move(1430, 990);
    const card = page.getByRole('button', { name: '지식 그래프 보기', exact: true });
    await expect(card).toContainText('지식 요약을 불러오는 중');
    const before = (await card.boundingBox())!;
    release();
    await expect(card).toContainText('분석이 끝나면 지식 그래프가 여기에 나타납니다.');
    expect(Math.abs((await card.boundingBox())!.height - before.height)).toBeLessThan(28);
    for (const width of [1180, 1600, 1440]) {
      await page.setViewportSize({ width, height: 1000 });
      await page.mouse.move(width - 1, 990);
      await expect(card).not.toHaveAttribute('aria-busy', 'true');
      const height = (await card.boundingBox())!.height;
      await page.waitForTimeout(200);
      expect((await card.boundingBox())!.height).toBe(height);
    }
    await page.screenshot({ path: '/tmp/knoria-deck-stable.png' });
  } finally {
    release();
    await request.delete(`/api/projects/${id}`, { data: { confirm: name } });
  }
});

test('background source refresh failure keeps settled figures without pointer input', async ({
  page,
  request,
}) => {
  const name = 'Background knowledge stability';
  const { id } = await (await request.post('/api/projects', { data: { name } })).json();
  let reads = 0;
  try {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.route(`**/api/projects/${id}/knowledge/source-graph?*`, (route) => {
      reads++;
      return reads === 1
        ? route.fulfill({
            json: {
              graph_revision: 'r1',
              canonical_version: null,
              has_usable_knowledge: true,
              indexed: { documents: 1, nodes: 2, edges: 1 },
              source_revisions: [],
              nodes: [],
              edges: [],
              next: null,
            },
          })
        : route.fulfill({ status: 503, json: { detail: 'Temporarily unavailable' } });
    });
    await page.goto(`/projects/${id}`);
    await page.mouse.move(1430, 990);
    const figures = page.locator('.knowledge-deck .deck-figure strong');
    await expect(figures).toHaveText(['2', '1', '1']);
    const before = await page.locator('.knowledge-deck').boundingBox();
    await expect.poll(() => reads, { timeout: 9000 }).toBeGreaterThan(1);
    await expect(figures).toHaveText(['2', '1', '1']);
    expect((await page.locator('.knowledge-deck').boundingBox())!.height).toBe(before!.height);
    await expect(page.locator('.deck-loading')).toHaveCount(0);
  } finally {
    await request.delete(`/api/projects/${id}`, { data: { confirm: name } });
  }
});
