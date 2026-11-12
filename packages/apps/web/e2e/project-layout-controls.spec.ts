import { openKnowledgeReview } from './conversation-navigation';
import { expect, test } from '@playwright/test';

for (const width of [1920, 390]) {
  test(`project list uses available width at ${width}px`, async ({ page, request }) => {
    const name = `Project width ${width}`;
    const { id } = await (await request.post('/api/projects', { data: { name } })).json();
    try {
      await page.setViewportSize({ width, height: 1000 });
      await page.goto('/');
      await expect(page.getByRole('heading', { name })).toBeVisible();
      const heading = (await page.locator('.page-heading').boundingBox())!;
      expect(heading.width).toBeGreaterThan(width * (width > 1000 ? 0.9 : 0.85));
      expect(heading.x).toBeLessThanOrEqual(64);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
        true,
      );
      if (width === 1920) await page.screenshot({ path: '/tmp/knoria-projects-wide.png' });
    } finally {
      await request.delete(`/api/projects/${id}`, { data: { confirm: name } });
    }
  });
}

test('review filters share the toolbar row and leave more room for the workspace', async ({
  page,
  request,
}) => {
  const name = 'Review toolbar layout';
  const { id } = await (await request.post('/api/projects', { data: { name } })).json();
  try {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.route(`**/api/projects/${id}/knowledge/review/settings`, (route) =>
      route.fulfill({ json: { enabled: true, mode: 'review' } }),
    );
    await page.goto(`/projects/${id}`);
    // The review inbox opens from the knowledge deck; registered definitions are its own tab.
    const review = await openKnowledgeReview(page);
    await review.getByRole('tab', { name: '정의·근거', exact: true }).click();
    const resolved = page.getByRole('checkbox', { name: '처리한 판단도 보기' });
    const observations = page.getByRole('checkbox', { name: '자료 등록 내역도 보기' });
    await expect(resolved).toBeVisible();
    const toolbar = (await page.locator('.knowledge-review-toolbar').boundingBox())!;
    const first = (await resolved.boundingBox())!;
    const second = (await observations.boundingBox())!;
    expect(Math.abs(first.y - second.y)).toBeLessThan(2);
    expect(first.y).toBeGreaterThanOrEqual(toolbar.y);
    expect(second.y + second.height).toBeLessThanOrEqual(toolbar.y + toolbar.height);
    expect(first.x).toBeGreaterThan(toolbar.x + toolbar.width / 2);
    await page.screenshot({ path: '/tmp/knoria-review-toolbar.png' });
    await page.setViewportSize({ width: 390, height: 844 });
    await expect(resolved).toBeVisible();
    await expect(observations).toBeVisible();
    expect(
      await page
        .locator('.knowledge-review-inbox')
        .evaluate((el) => el.scrollWidth <= el.clientWidth),
    ).toBe(true);
  } finally {
    await request.delete(`/api/projects/${id}`, { data: { confirm: name } });
  }
});
