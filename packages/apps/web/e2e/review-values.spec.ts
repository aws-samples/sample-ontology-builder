import { openKnowledgeReview } from './conversation-navigation';
import { expect, test } from '@playwright/test';
import {
  showcase,
  showcaseSnapshot,
  knowledgePage,
  metricDecision,
  routeDecisions,
} from './showcase';

for (const width of [1440, 390]) {
  test(`source evidence groups keep exceptions and scroll within the review at ${width}px`, async ({
    page,
    request,
  }) => {
    const name = 'e2e value evidence';
    const response = await request.post('/api/projects', { data: { name } });
    const { id } = await response.json();
    try {
      await showcase(page, id);
      const base = showcaseSnapshot.tables[0];
      let version = 12;
      const examples = Array.from({ length: 30 }, (_, n) => ({
        ...base,
        id: `shop.sample_${n}`,
        name: `sample_${n}`,
        label: `Sample ${String(n).padStart(2, '0')}`,
        columns: [
          {
            ...base.columns[0],
            name: 'status',
            label: '수집 상태',
            type: 'string',
            role: 'code',
            source_description: 'Missing: _; A: collected',
            proposed_no_value_marker: '_',
            proposed_no_value_share: 0.25,
            value_review_required: true,
            value_resolutions: [
              {
                value: '_',
                meaning: 'unknown',
                state: 'unresolved',
                basis: 'test',
                rule_id: 'approved-scope',
                source_conflict: false,
                claims: [],
                join_policy: 'raw_equality',
                row_policy: 'preserve',
              },
            ],
          },
        ],
      }));
      // The 30 `_` markers are observations, a decision to no one (f88fba4b). What opens the
      // analysis's window is a real one: visitors counted by a different column.
      const metrics = showcaseSnapshot.metrics.map((m) =>
        m.id === 'shop.sessions:visitors'
          ? { ...m, proposed: { ...m, proposed: null, target_column: 'id', aggregation: 'count' } }
          : m,
      );
      await routeDecisions(page, id, [
        metricDecision({ id: 'shop.sessions:visitors', label: 'Visitors', table: 'shop.sessions' }),
      ]);
      const openReview = async () => {
        // The deck lives in the conversation sidebar (its drawer on a narrow screen).
        const review = await openKnowledgeReview(page);
        // The analysis's proposals, all of them, from the review workspace's tools.
        await review.locator('summary').filter({ hasText: '검토 도구' }).click();
        await review.getByRole('button', { name: /^분석이 제안한 변경/ }).click();
      };
      await page.route(`**/api/projects/${id}/knowledge/pages`, (route) =>
        route.fulfill(
          knowledgePage({
            json: {
              version: {
                version,
                status: 'active',
                applied: 'approved',
                created_at: '2026-10-09T00:00:00Z',
              },
              snapshot: {
                ...showcaseSnapshot,
                version,
                project_id: id,
                tables: [...showcaseSnapshot.tables, ...examples],
                metrics,
              },
            },
          }),
        ),
      );
      await page.setViewportSize({ width, height: 900 });
      await page.goto(`/projects/${id}`);
      await openReview();
      await page.getByRole('button', { name: /값 없음 표기 묶음 검토/ }).click();
      const dialog = page.getByRole('dialog', { name: '값 없음 표기 — 근거별 검토' });
      await expect(dialog.getByRole('checkbox')).toHaveCount(30);
      await dialog.getByRole('button', { name: '이 묶음 선택' }).click();
      await dialog.getByRole('checkbox').first().uncheck();
      await expect(dialog.getByText('29개 선택', { exact: true })).toBeVisible();
      expect(await dialog.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
      if (width > 640) {
        const header = await dialog.locator('.dialog-header').boundingBox();
        const list = dialog.locator('.no-value-batch-items');
        await list.hover();
        await page.mouse.wheel(0, 1400);
        await expect.poll(() => list.evaluate((el) => el.scrollTop)).toBeGreaterThan(0);
        expect(await dialog.locator('.dialog-header').boundingBox()).toEqual(header);
      }
      await dialog.getByRole('button', { name: '선택한 29개 제안 거절' }).click();
      const saved = await page.evaluate(
        (projectId) => JSON.parse(localStorage.getItem(`knoria:draft:${projectId}`)!),
        id,
      );
      expect(saved.changes).toHaveLength(29);
      expect(saved.changes.every((c: { table: string }) => c.table !== 'shop.sample_0')).toBe(true);
      expect(saved.base).toBe(12);
      await page.screenshot({ path: `../../../docs/local/review-values/batch-${width}.png` });
      await page.keyboard.press('Escape');
      await expect(dialog).not.toBeVisible();
      await expect(
        page
          .getByRole('dialog', { name: '지식 검토함', exact: true })
          .locator('.review-workspace-detail'),
      ).toBeVisible();
      // A stored draft outlives the page, but its old evidence no longer locks the
      // group when a later version changes the source definition.
      version = 13;
      for (const table of examples) table.columns[0].source_description = 'Missing: _; A: received';
      await page.reload();
      await openReview();
      await page.getByRole('button', { name: /값 없음 표기 묶음 검토/ }).click();
      await expect(dialog.getByRole('checkbox')).toHaveCount(30);
      await expect(dialog.locator('input[type="checkbox"]:disabled')).toHaveCount(0);
      await dialog.getByRole('button', { name: '이 묶음 선택' }).click();
      await expect(dialog.getByText('30개 선택', { exact: true })).toBeVisible();
      await page.screenshot({
        path: `../../../docs/local/review-values/review-again-${width}.png`,
      });
    } finally {
      expect((await request.delete(`/api/projects/${id}`, { data: { confirm: name } })).ok()).toBe(
        true,
      );
    }
  });
}
