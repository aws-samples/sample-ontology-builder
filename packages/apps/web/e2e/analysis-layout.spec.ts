import { expect, test } from '@playwright/test';
import { showcase } from './showcase';

const NAME = 'e2e analysis layout';
let id = '';

test.beforeEach(async ({ page, request }) => {
  id = (await (await request.post('/api/projects', { data: { name: NAME } })).json()).id;
  await showcase(page, id);
  const tables = ['orders', 'returns', 'customers'];
  await page.route(`**/api/projects/${id}/sources/s1/analyses?*`, (route) =>
    route.fulfill({
      json: {
        analyses: [
          {
            id: 'a1',
            source_id: 's1',
            status: 'succeeded',
            stage: 'done',
            budget_bytes: 10e9,
            scanned_bytes: 2e9,
            table_count: tables.length,
            profiled_done: tables.length,
            interpreted_done: tables.length,
            tables: tables.map((table) => ({
              database: 'shop',
              table,
              status: 'profiled',
              scanned_bytes: 4e8,
              error: '',
            })),
            relationships: { join: 2 },
            interpreted: tables.length,
            metrics: 3,
            knowledge_version: 12,
            started_at: '2026-12-20T00:00:00Z',
            finished_at: '2026-12-20T00:04:00Z',
            error: '',
          },
        ],
      },
    }),
  );
});

test.afterEach(async ({ request }) => {
  await request.delete(`/api/projects/${id}`, { data: { confirm: NAME } });
});

test('the last step reads as the others, and the search row reaches both edges', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(`/projects/${id}?open=databases&source=s1`);
  await page.getByRole('tab', { name: '분석' }).click();

  // Every step's name starts at the left of its mark, and the last mark ends the line.
  const steps = page.locator('.analysis-pipeline > li');
  await expect(steps).toHaveCount(5);
  for (const step of await steps.all()) {
    const mark = (await step.locator('.pipeline-mark').boundingBox())!;
    const name = (await step.locator('strong').boundingBox())!;
    expect(name.x).toBeCloseTo(mark.x, 0);
  }

  // The search row is a band over the table panel: as wide as the panel inside its lines.
  const panel = (await page.locator('.analysis-table-browser').boundingBox())!;
  const band = (await page.locator('.analysis-table-tools').boundingBox())!;
  expect(band.x - panel.x).toBeLessThanOrEqual(1);
  expect(panel.x + panel.width - (band.x + band.width)).toBeLessThanOrEqual(1);
});
