import { expect, test, type Locator } from '@playwright/test';
import { showcase } from './showcase';

const NAME = 'e2e sources on a phone';
let id = '';

test.beforeEach(async ({ page, request }) => {
  const made = await request.post('/api/projects', { data: { name: NAME, description: '' } });
  id = (await made.json()).id;
  await showcase(page, id, {});
  await page.setViewportSize({ width: 390, height: 844 });
});
test.afterEach(async ({ request }) => {
  await request.delete(`/api/projects/${id}`, { data: { confirm: NAME } });
});

test('a connected database keeps its buttons inside the window', async ({ page }) => {
  await page.goto(`/projects/${id}?open=databases`);
  const dialog = page.locator('.sources-modal[open]');
  const row = dialog.locator('.database-row').first();
  await expect(row).toBeVisible();
  const frame = (await dialog.boundingBox())!;
  const card = (await row.boundingBox())!;
  expect(card.x + card.width).toBeLessThanOrEqual(frame.x + frame.width);
  for (const button of await dialog.getByRole('button').all()) {
    const box = (await button.boundingBox())!;
    expect(box.x + box.width, await button.innerText()).toBeLessThanOrEqual(frame.x + frame.width);
  }
  // The name is read whole; the ways into it stand below it.
  const name = row.locator('strong');
  expect(await name.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(0);
  expect((await row.getByRole('button').first().boundingBox())!.y).toBeGreaterThan(
    (await name.boundingBox())!.y,
  );
});

test('what a source is reads in lines, not in a column of words beside its tabs', async ({
  page,
}) => {
  await page.goto(`/projects/${id}?open=databases`);
  await page.locator('.database-row-actions .button').first().click();
  const said = page.locator('.source-header .source-meta');
  await expect(said).toBeVisible();
  const box = (await said.boundingBox())!;
  expect(box.width).toBeGreaterThan(260);
  expect(box.height).toBeLessThan(60);
});

/** Controls whose words take a second line, or that stand outside the window they are in. */
const askew = (controls: Locator) =>
  controls.evaluateAll((all) =>
    all
      .filter((control) => {
        const range = document.createRange();
        range.selectNodeContents(control);
        const words = [...range.getClientRects()].filter((r) => r.width > 0);
        const window = control.closest('dialog')!.getBoundingClientRect();
        return (
          Math.max(...words.map((r) => r.top)) >= Math.min(...words.map((r) => r.bottom)) ||
          control.getBoundingClientRect().right > window.right
        );
      })
      .map((control) => control.textContent),
  );

for (const language of ['ko', 'en', 'ja'])
  test(`in ${language} the tabs of a table and of a metric are whole words inside the window`, async ({
    page,
  }) => {
    await page.addInitScript((value) => localStorage.setItem('knoria.language', value), language);
    await page.goto(`/projects/${id}?open=databases&source=s1`);
    const dialog = page.locator('.sources-modal[open]');
    await dialog.locator('.source-tabs').first().getByRole('tab').nth(2).click();
    const table = dialog.locator('.explorer-tabs').getByRole('tab');
    await expect(table.first()).toBeVisible();
    expect(await askew(table)).toEqual([]);

    await page.goto(`/projects/${id}?open=knowledge`);
    await page.locator('.knowledge-summary button').nth(2).click();
    const detail = page.locator('.knowledge-inspector');
    await detail.locator('li button').filter({ hasText: 'Revenue' }).first().click();
    const tabs = detail.locator('.inspector-tabs').getByRole('tab');
    await expect(tabs.first()).toBeVisible();
    expect(await askew(tabs)).toEqual([]);
    expect(await askew(detail.locator('.edit-button'))).toEqual([]);
  });

test('a document is read by its whole name on a phone, its state under it', async ({ page }) => {
  const doc = (id: string, name: string, more: object) => ({
    id,
    project_id: 'p',
    name,
    media_type: 'application/pdf',
    size: 1_800_000,
    uploaded_by: 'u1',
    uploaded_at: '2026-10-01T00:00:00Z',
    status: 'analyzed',
    stage: 'done',
    segments: 1,
    extracted: 1,
    analysis_version: 1,
    error: '',
    summary: '',
    concepts: {},
    ...more,
  });
  const names = ['분기별 매출 집계 기준 2026.pdf', '반품 사유 코드표 정리본.pdf'];
  const failed = '파일을 열 수 없습니다. 다른 형식으로 저장해 다시 올려 주세요.';
  await page.route(`**/api/projects/${id}/documents?standalone=true`, (route) =>
    route.fulfill({
      json: {
        documents: [
          doc('d1', names[0], {}),
          doc('d2', names[1], { status: 'processing', analysis_version: null }),
          doc('d3', '상담 녹음.m4a', { status: 'failed', analysis_version: null, error: failed }),
        ],
      },
    }),
  );
  await page.goto(`/projects/${id}?open=documents`);
  const rows = page.locator('.document-list > li');
  for (const [at, name] of names.entries()) {
    const said = rows.nth(at).getByText(name);
    await expect(said).toBeVisible();
    expect(await said.evaluate((el) => el.scrollWidth - el.clientWidth), name).toBe(0);
    const state = (await rows.nth(at).locator('.document-status').boundingBox())!;
    const box = (await said.boundingBox())!;
    expect(state.y).toBeGreaterThan(box.y + box.height);
    expect(Math.abs(state.x - box.x)).toBeLessThanOrEqual(1);
  }
  const reason = rows.nth(2).getByText(failed);
  expect(await reason.evaluate((el) => el.scrollWidth - el.clientWidth)).toBe(0);
});

for (const language of ['ko', 'en', 'ja'])
  test(`in ${language} the languages the documents miss leave the list inside the window`, async ({
    page,
  }) => {
    await page.addInitScript((value) => localStorage.setItem('knoria.language', value), language);
    await page.route(`**/api/projects/${id}/documents/translations`, (route) =>
      route.fulfill({
        json: {
          languages: ['ko', 'en', 'ja'],
          base_language: 'ko',
          counts: { en: { done: 3, missing: 2 }, ja: { done: 5, missing: 0 } },
          last: null,
        },
      }),
    );
    await page.goto(`/projects/${id}?open=documents`);
    const dialog = page.locator('.sources-modal[open]');
    const fill = dialog.locator('.translation-status').getByRole('button');
    await expect(fill).toBeVisible();
    expect(await askew(dialog.locator('.documents-toolbar .button'))).toEqual([]);
    expect(await askew(fill)).toEqual([]);
  });

test('what each source holds is said in one line of the list of sources', async ({ page }) => {
  await page.goto(`/projects/${id}`);
  await page.getByRole('button', { name: '사이드바 열기' }).click();
  await page.locator('.conversation-sidebar-dialog[open] .deck-source-card').click();
  const captions = page.locator('.sources-modal[open] .sources-category-caption');
  await expect(captions).toHaveCount(3);
  for (const caption of await captions.all()) {
    const lines = await caption.evaluate((element) => {
      const range = document.createRange();
      range.selectNodeContents(element);
      return new Set([...range.getClientRects()].map((r) => Math.round(r.top))).size;
    });
    expect(lines, await caption.innerText()).toBe(1);
  }
});
