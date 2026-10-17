import { expect, test } from '@playwright/test';

// The web source's own routes are answered here (no site is fetched by an e2e run); the
// project is the in-memory API's, deleted after the test.
const made: { id: string; name: string }[] = [];
test.afterEach(async ({ request }) => {
  for (const { id, name } of made.splice(0)) {
    const gone = await request.delete(`/api/projects/${id}`, { data: { confirm: name } });
    expect(gone.ok()).toBe(true);
  }
});

test('a website is found, its sections chosen with caps, and its import started', async ({
  page,
  request,
}) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  const created = await request.post('/api/projects', { data: { name: 'Web source test' } });
  const { id } = await created.json();
  made.push({ id, name: 'Web source test' });
  const source = {
    id: 'web-ui',
    start_url: 'https://docs.example.com/',
    version: 1,
    phase: 'previewing',
    error: '',
    listed: 0,
    in_scope: 0,
    robots_blocked: 0,
    sections: [],
    caps: { pages: 5000, tokens: 5000000, usd: 30 },
    round: 0,
    fetched: 0,
    known: 0,
    failed_pages: 0,
    measured_usd: 0,
    measured_tokens: 0,
    refresh: false,
    unchanged: 0,
    new_pages: 0,
    summary_key: '',
    collection_id: '',
    import_id: '',
  };
  const preview = {
    mode: 'sitemap',
    sitemaps: ['https://docs.example.com/sitemap.xml'],
    sitemap_errors: [],
    left_out: {},
    sections: {
      name: '/',
      pages: 3400,
      lastmod: ['2020-01-01', '2026-10-08'],
      children: [
        {
          name: 'admin',
          pages: 2560,
          lastmod: ['2023-07-26', '2026-10-21'],
          children: [
            { name: 'manage', pages: 809, lastmod: null, children: [] },
            { name: 'enroll', pages: 120, lastmod: null, children: [] },
          ],
        },
        { name: 'dev', pages: 658, lastmod: ['2019-04-01', '2026-10-08'], children: [] },
        { name: 'partner', pages: 176, lastmod: null, children: [] },
      ],
    },
    estimate: {
      pages: 3400,
      tokens: 4080000,
      fetch_minutes: 18.9,
      upper_bound_all_sonnet_full: { dollars: 186, hours: 3.5 },
    },
  };
  let current = { ...source };
  const started: unknown[] = [];
  await page.route(`**/api/projects/${id}/web-sources`, (route) =>
    route.request().method() === 'POST'
      ? route.fulfill({ status: 201, json: { source: current } })
      : route.fulfill({ json: { sources: current.phase === 'previewing' ? [] : [current] } }),
  );
  // The dialog reads the source without its page details (?details=false): the preview
  // stays in that answer while the source is previewed.
  const one = `/api/projects/${id}/web-sources/web-ui`;
  await page.route(
    (url) => url.pathname.endsWith(one),
    (route) => {
      // Found once asked: the worker's preview.
      if (current.phase === 'previewing') {
        current = { ...current, phase: 'previewed', version: 2, listed: 3400, in_scope: 3400 };
      }
      return route.fulfill({ json: { source: current, preview, report: null } });
    },
  );
  await page.route(`**/api/projects/${id}/web-sources/web-ui/start`, (route) => {
    started.push(route.request().postDataJSON());
    current = { ...current, phase: 'crawling', version: 3, known: 2560, fetched: 120 };
    return route.fulfill({ status: 202, json: { source: current } });
  });
  await page.goto(`/projects/${id}?open=documents`);
  // One library for files, folders and websites: a website is one kind of document added.
  await page.getByRole('button', { name: '문서 추가', exact: true }).click();
  await page
    .getByRole('dialog', { name: '문서 추가', exact: true })
    .getByRole('button', { name: /^웹사이트/ })
    .click();
  const dialog = page.getByRole('dialog', { name: '웹 사이트' });
  await dialog.getByLabel('시작 URL').fill('https://docs.example.com/');
  await dialog.getByRole('button', { name: '페이지 찾기' }).click();
  await expect(dialog.getByText(/페이지 3400개/)).toBeVisible();
  await dialog.getByRole('checkbox', { name: /admin/ }).check();
  await expect(dialog.getByText(/선택 2560페이지/)).toBeVisible();
  await expect(dialog.getByRole('button', { name: '가져오기 시작' })).toBeDisabled();
  await dialog.getByRole('checkbox', { name: '견적과 상한을 확인했습니다' }).check();
  await page.screenshot({ path: '../../../docs/local/ui-review/web-source.png', fullPage: true });
  await dialog.getByRole('button', { name: '가져오기 시작' }).click();
  await expect(dialog.getByText(/120 \/ 2560페이지/)).toBeVisible();
  expect(started).toEqual([
    {
      version: 2,
      sections: ['admin'],
      caps: { pages: 5000, tokens: 5000000, usd: 30 },
      confirm: true,
    },
  ]);
});
