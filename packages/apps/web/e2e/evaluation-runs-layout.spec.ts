import { expect, test } from '@playwright/test';
import { showcase } from './showcase';

const summary = (i: number, patch: Record<string, unknown> = {}) => ({
  id: `run-${i}`,
  status: 'completed',
  created_at: `2026-10-${String(10 + i).padStart(2, '0')}T03:00:00Z`,
  base_version: 20 + i,
  model_id: '',
  candidate_model_id: '',
  compare: false,
  cases: 47,
  completed: 47,
  passed: 38,
  failed: 6,
  unverified: 3,
  improved: 0,
  regressed: 0,
  changed: 0,
  intended: 0,
  needs_acknowledgement: 0,
  billed_bytes: 0,
  max_scan_bytes: 10737418240,
  unknown_bytes: 0,
  cancel_requested: false,
  latency_p50_ms: 1800 + i * 10,
  revision: 1,
  error: '',
  ...patch,
});

for (const width of [1440, 390]) {
  test(`runs list newest first, the newest open beside or below it at ${width}px`, async ({
    page,
    request,
  }) => {
    const name = `e2e evaluation runs ${width}`;
    const made = await request.post('/api/projects', { data: { name } });
    const projectId = (await made.json()).id;
    const runs = [
      ...Array.from({ length: 9 }, (_, i) => summary(i)),
      summary(9, { status: 'running', completed: 12, passed: 0, failed: 0, unverified: 47 }),
    ];
    try {
      await showcase(page, projectId);
      await page.route(`**/api/projects/${projectId}/evaluations/cases**`, (route) =>
        route.fulfill({ json: { cases: [], total: 0 } }),
      );
      await page.route(`**/api/projects/${projectId}/evaluations/runs`, (route) =>
        route.fulfill({ json: { runs } }),
      );
      await page.route(`**/api/projects/${projectId}/evaluations/runs/*`, (route) => {
        const id = new URL(route.request().url()).pathname.split('/').pop()!;
        const sum = runs.find((r) => r.id === id)!;
        return route.fulfill({
          json: {
            ...sum,
            summary: sum,
            cases: [],
            results: [],
            today: '2026-10-20',
            matched: 0,
          },
        });
      });
      await page.setViewportSize({ width, height: 900 });
      await page.goto(`/projects/${projectId}`);
      if (width <= 1100) await page.locator('.deck-fold').click();
      await page.getByRole('button', { name: '지식 그래프 보기', exact: true }).click();
      await page
        .getByRole('dialog', { name: '지식 그래프', exact: true })
        .getByRole('button', { name: '지식 평가', exact: true })
        .click();
      const dialog = page.getByRole('dialog', { name: '지식 평가', exact: true });
      await dialog.getByRole('button', { name: '평가 실행', exact: true }).click();
      const list = dialog.getByRole('region', { name: '평가 기록' });
      const rows = list.getByRole('listitem');
      await expect(rows).toHaveCount(6);
      // The running run is newest, open by default, and shows its progress.
      const first = rows.first().getByRole('button');
      await expect(first).toHaveAttribute('aria-pressed', 'true');
      await expect(first.getByText('12 / 47건 확인')).toBeVisible();
      await expect(first.getByText(/미검증/)).toHaveCount(0);
      const detail = dialog.getByRole('region', { name: '결과' });
      await expect(detail.getByText('실행 중')).toBeVisible();

      const listBox = (await list.boundingBox())!;
      const detailBox = (await detail.boundingBox())!;
      if (width >= 1000) expect(detailBox.x).toBeGreaterThan(listBox.x + listBox.width);
      else expect(detailBox.y).toBeGreaterThan(listBox.y + listBox.height - 1);
      const content = dialog.locator('.evaluation-tab-content');
      expect(await content.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
      await page.screenshot({ path: `../../../docs/local/ui-review/evaluation-runs-${width}.png` });

      // Another run opens in the same place; the pager reaches the oldest.
      await rows.nth(1).getByRole('button').click();
      await expect(rows.nth(1).getByRole('button')).toHaveAttribute('aria-pressed', 'true');
      await expect(detail.getByText('완료')).toBeVisible();
      await list
        .getByRole('navigation', { name: '평가 기록 페이지' })
        .getByRole('button', { name: /다음/ })
        .click();
      await expect(rows).toHaveCount(4);
    } finally {
      expect(
        (await request.delete(`/api/projects/${projectId}`, { data: { confirm: name } })).ok(),
      ).toBe(true);
    }
  });
}
