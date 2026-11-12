import { openKnowledgeReview } from './conversation-navigation';
import { expect, test } from '@playwright/test';
import {
  changeDecision,
  routeDecisions,
  showcase,
  showcaseChanges,
  showcaseReviewDecisions,
} from './showcase';

const NAME = 'e2e pending review layout';
let id = '';
test.beforeEach(async ({ page, request }) => {
  const made = await request.post('/api/projects', { data: { name: NAME, description: '' } });
  id = (await made.json()).id;
  await showcase(page, id, { review: true });
  const changes = Array.from({ length: 40 }, (_, index) => ({
    ...showcaseChanges[0],
    id: `cs-${index}`,
    title: `Document term ${index + 1}`,
    evidence_by_change: { '0': ['document:doc-1#analysis-1/segment-1'] },
  }));
  await page.route(`**/api/projects/${id}/knowledge/changes?**`, (route) =>
    route.fulfill({ json: { changes } }),
  );
  await routeDecisions(page, id, [...changes.map(changeDecision), ...showcaseReviewDecisions]);
  await page.route(`**/api/projects/${id}/documents/doc-1**`, (route) => {
    const url = new URL(route.request().url());
    const location = { kind: 'section', page: null, start_s: null, end_s: null };
    if (url.pathname.endsWith('/outline')) {
      expect(url.searchParams.get('version')).toBe('1');
      return route.fulfill({
        json: {
          document_id: 'doc-1',
          analysis_version: 1,
          items: [0, 1].map((index) => ({
            ...location,
            index,
            title: `Part ${index + 1}`,
            has_image: false,
            summary: '',
            evidence: 0,
          })),
        },
      });
    }
    if (url.pathname.endsWith('/segments')) {
      expect(url.searchParams.get('version')).toBe('1');
      const index = Number(url.searchParams.get('start'));
      return route.fulfill({
        json: {
          total: 2,
          segments: [
            {
              ...location,
              index,
              title: `Part ${index + 1}`,
              text: `# Source\n\n- **Original evidence** in section ${index + 1}`,
              blocks: [],
              image_key: null,
            },
          ],
        },
      });
    }
    return route.fulfill({
      json: { id: 'doc-1', name: 'glossary.md', media_type: 'text/markdown', analysis_version: 4 },
    });
  });
});
test.afterEach(async ({ request }) => {
  expect((await request.delete(`/api/projects/${id}`, { data: { confirm: NAME } })).ok()).toBe(
    true,
  );
});

for (const width of [1440, 390]) {
  test(`pending review fixes the toolbar and opens the cited source at ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.goto(`/projects/${id}`);
    // The deck lives in the conversation sidebar (its drawer on a narrow screen).
    const review = await openKnowledgeReview(page);
    // Every waiting set, from the review workspace's tools.
    await review.locator('summary').filter({ hasText: '검토 도구' }).click();
    await review.getByRole('button', { name: /^검토 대기 제안/ }).click();
    const dialog = review.locator('.review-workspace-detail');
    await expect(dialog.getByRole('combobox', { name: '모든 변경' })).toBeVisible();
    const toolbar = dialog.locator('.pending-review-toolbar');
    const top = (await toolbar.boundingBox())!.y;
    const list = dialog.locator('.decision-list > ul');
    await expect(list.locator('li')).toHaveCount(25);
    await list.hover();
    await page.mouse.wheel(0, 1800);
    await expect.poll(() => list.evaluate((el) => el.scrollTop)).toBeGreaterThan(0);
    expect((await toolbar.boundingBox())!.y).toBe(top);
    expect(await review.evaluate((el) => el.scrollHeight <= el.clientHeight + 1)).toBe(true);
    expect(await review.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
    await expect(dialog.getByRole('region', { name: '현재 지식과의 연결' })).toHaveCount(0);
    await dialog.getByRole('button', { name: /Document term 25/ }).click();
    await expect(dialog.getByRole('combobox', { name: '모든 변경' })).toBeVisible();
    await dialog.getByRole('button', { name: '근거 1 · 구간 2' }).click();
    const source = page.getByRole('dialog', { name: '근거 문서', exact: true });
    await expect(source.getByText('glossary.md')).toBeVisible();
    await expect(source.getByText('분석 v1 · 근거 구간 2')).toBeVisible();
    await expect(source.locator('li')).toHaveText('Original evidence in section 2');
    await expect(source.locator('li strong')).toHaveText('Original evidence');
    await page.keyboard.press('Escape');
    await expect(source).not.toBeVisible();
    await expect(dialog).toBeVisible();
    await expect(dialog.locator('.decision-detail h3')).toHaveText('Document term 25');
    if (process.env.KNORIA_REVIEW_SHOTS) {
      await page.screenshot({ path: `../../../docs/local/ui-review/pending-${width}.png` });
    }
  });
}
