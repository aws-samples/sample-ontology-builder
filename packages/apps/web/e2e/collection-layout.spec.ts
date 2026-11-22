import { expect, test } from '@playwright/test';
import { showcase } from './showcase';

// Every project made here is deleted after its test: the in-memory API is shared by every
// spec, and one left behind took the first-project button from the specs after this one.
const made: { id: string; name: string }[] = [];
test.afterEach(async ({ request }) => {
  for (const { id, name } of made.splice(0)) {
    const gone = await request.delete(`/api/projects/${id}`, { data: { confirm: name } });
    expect(gone.ok()).toBe(true);
  }
});

for (const viewport of [
  { width: 1440, height: 1000 },
  { width: 390, height: 844 },
]) {
  test(`collection keeps its overview and toolbar fixed at ${viewport.width}px`, async ({
    page,
    request,
  }) => {
    await page.setViewportSize(viewport);
    const created = await request.post('/api/projects', {
      data: { name: 'Collection layout test', description: '' },
    });
    const { id } = await created.json();
    made.push({ id, name: 'Collection layout test' });
    const item = {
      id: 'import-ui',
      collection_id: 'collection-ui',
      version: 1,
      phase: 'analyzing',
      total: 30,
      completed: 29,
      failed: 0,
      unchanged: 0,
      error: '',
      warnings: [],
      change_ids: [],
    };
    const collection = {
      id: 'collection-ui',
      name: 'Documentation',
      active_import: '',
      pending_import: item.id,
      documents: 30,
      import: item,
    };
    const units = Array.from({ length: 30 }, (_, i) => ({
      document_id: `doc-${i}`,
      path: `admin/guide-${i}.md`,
      title: i === 0 ? 'Reading a large document' : `Administration guide ${i}`,
      change: 'new',
      metadata: {
        description:
          'Instructions and reference material for administrators. A concise summary replaces the raw front matter.',
      },
      document: {
        id: `doc-${i}`,
        status: i === 0 ? 'processing' : 'analyzed',
        stage: i === 0 ? 'extract' : 'done',
        segments: 173,
        extracted: i === 0 ? 81 : 173,
        error: '',
        quality: null,
      },
    }));
    await page.route(`**/api/projects/${id}/knowledge/review/settings`, (route) =>
      route.fulfill({ json: { enabled: true, mode: 'observe' } }),
    );
    await page.route(`**/api/projects/${id}/document-collections`, (route) =>
      route.fulfill({ json: { collections: [collection] } }),
    );
    await page.route(`**/api/projects/${id}/document-collections/imports/${item.id}**`, (route) =>
      route.fulfill({
        json: {
          collection,
          import: item,
          items: units,
          total: 30,
          directories: [{ name: 'admin', path: 'admin', count: 30 }],
          tables: [],
          counts: { new: 30, changed: 0, unchanged: 0 },
          skipped: [],
        },
      }),
    );
    await page.goto(`/projects/${id}?open=documents`);
    // The review inbox is in the knowledge deck, once, and not among the shell controls.
    await expect(
      page
        .locator('.arrival-part')
        .getByRole('button', { name: '지식 검토함', exact: true, includeHidden: true }),
    ).toHaveCount(1);
    await expect(
      page
        .locator('.workspace-project-controls')
        .getByRole('button', { name: '지식 검토함', exact: true, includeHidden: true }),
    ).toHaveCount(0);
    await page.getByRole('button', { name: /Documentation/ }).click();
    const dialog = page.getByRole('dialog', { name: 'Documentation', exact: true });
    await expect(dialog.getByText('Reading a large document')).toBeVisible();
    // The run's strip (state, bar, facts), held across tabs above what scrolls.
    const overview = dialog.locator('.collection-hero');
    const filters = dialog.locator('.collection-filters');
    // Measured once the window has settled (its fonts and the run's strip laid out, and
    // its content's opening, 8px up, run out: on a slow runner it outlasts a quiet 200ms).
    await page.evaluate(() => document.fonts.ready);
    await dialog.evaluate((el) =>
      Promise.all(
        el
          .getAnimations({ subtree: true })
          .filter((animation) => animation.effect?.getComputedTiming().iterations !== Infinity)
          .map((animation) => animation.finished),
      ),
    );
    await expect
      .poll(async () => {
        const first = (await overview.boundingBox())?.y;
        await page.waitForTimeout(200);
        return first === (await overview.boundingBox())?.y;
      })
      .toBe(true);
    const before = await overview.boundingBox();
    const filterBefore = await filters.boundingBox();
    await dialog.locator('.collection-browser').evaluate((el) => {
      el.scrollTop = el.scrollHeight;
    });
    await expect
      .poll(() => dialog.locator('.collection-browser').evaluate((el) => el.scrollTop))
      .toBeGreaterThan(100);
    expect((await overview.boundingBox())?.y).toBe(before?.y);
    expect((await filters.boundingBox())?.y).toBe(filterBefore?.y);
    const bounds = await dialog.boundingBox();
    expect(bounds!.y + bounds!.height).toBeLessThanOrEqual(viewport.height);
    expect(await dialog.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
    await dialog.locator('.collection-browser').evaluate((el) => {
      el.scrollTop = 0;
    });
    await page.screenshot({
      path: `../../../docs/local/ui-review/collection-${viewport.width}.png`,
      fullPage: true,
    });
  });
}

test('review inbox in the knowledge deck does not add a page scroll row', async ({
  page,
  request,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const created = await request.post('/api/projects', { data: { name: 'Header controls' } });
  const { id } = await created.json();
  made.push({ id, name: 'Header controls' });
  await showcase(page, id);
  await page.route(`**/api/projects/${id}/knowledge/review/settings`, (route) =>
    route.fulfill({ json: { enabled: true, mode: 'observe' } }),
  );
  await page.goto(`/projects/${id}`);
  await expect(
    page.locator('.knowledge-deck').getByRole('button', { name: '지식 검토함', exact: true }),
  ).toBeVisible();
  await expect
    .poll(() => page.evaluate(() => document.documentElement.scrollHeight - window.innerHeight))
    .toBeLessThanOrEqual(1);
  await expect(page.getByLabel('질문', { exact: true })).toBeVisible();
  await page.screenshot({
    path: '../../../docs/local/ui-review/project-header.png',
    fullPage: true,
  });
});
