import { expect, test, type Page } from '@playwright/test';

// A source's settings, from the gear in its header: how it is connected, and what one
// analysis of it may scan, which its owner changes. The in-memory API connects no
// warehouse: the source is the one the routes below say, and so is what saving returns.

const NAME = 'e2e source settings';
const TIB = 1024 ** 4;
const GIB = 1024 ** 3;

const budget = (bytes: number | null) => ({
  bytes: bytes ?? TIB,
  is_default: bytes === null,
  default_bytes: TIB,
  min_bytes: 10 * GIB,
  max_bytes: 10 * TIB,
});

function warehouse(projectId: string, set: number | null) {
  return {
    id: 's1',
    project_id: projectId,
    kind: 'athena_glue',
    name: 'Sample warehouse',
    config: {
      role_arn: 'arn:aws:iam::111122223333:role/SampleReader',
      region: 'ap-northeast-2',
      table_bucket: '',
      catalog: '',
      connection: 'glue',
      databases: ['sample_sales'],
      workgroup: 'primary',
      output_location: 's3://sample-results/athena/',
    },
    status: 'ready',
    created_at: '2026-01-02T03:04:00Z',
    updated_at: '2026-01-02T03:04:00Z',
    capture: { captured_at: '2026-01-02T03:04:00Z', table_count: 2, catalog_key: 'k' },
    last_error: '',
    created_by: 'sample-owner',
    analysis_budget_bytes: set,
    settings_changed_by: set === null ? '' : 'sample-owner',
    settings_changed_at: set === null ? null : '2026-01-03T00:00:00Z',
    analysis_budget: budget(set),
  };
}

async function sourceOf(page: Page, projectId: string) {
  let set: number | null = null;
  const saved: unknown[] = [];
  const at = (path: string) => `**/api/projects/${projectId}${path}`;
  await page.route(at('/sources'), (r) =>
    r.fulfill({ json: { sources: [warehouse(projectId, set)] } }),
  );
  await page.route(at('/sources/s1'), (r) => r.fulfill({ json: warehouse(projectId, set) }));
  await page.route(at('/sources/s1/analyses'), (r) => r.fulfill({ json: { analyses: [] } }));
  await page.route(at('/sources/s1/catalog'), (r) =>
    r.fulfill({ json: { captured_at: '2026-01-02T03:04:00Z', databases: [], tables: [] } }),
  );
  await page.route(at('/sources/athena-glue/trust'), (r) =>
    r.fulfill({ json: { external_id: `knoria-${projectId}` } }),
  );
  await page.route(at('/sources/s1/settings'), (r) => {
    const body = r.request().postDataJSON() as { analysis_budget_bytes: number | null };
    saved.push(body);
    set = body.analysis_budget_bytes;
    return r.fulfill({ json: warehouse(projectId, set) });
  });
  return saved;
}

test.afterEach(async ({ request }) => {
  for (const { type, description } of test.info().annotations) {
    if (type !== 'project') continue;
    const gone = await request.delete(`/api/projects/${description}`, { data: { confirm: NAME } });
    expect(gone.ok()).toBe(true);
  }
});

test("an owner opens a source's settings from its gear and changes its analysis budget", async ({
  page,
  request,
}) => {
  const made = await request.post('/api/projects', { data: { name: NAME, description: '' } });
  const { id } = await made.json();
  test.info().annotations.push({ type: 'project', description: id });
  const saved = await sourceOf(page, id);
  await page.setViewportSize({ width: 1440, height: 900 });

  await page.goto(`/projects/${id}?open=databases`);
  await page.getByRole('button', { name: '분석·지식 보기' }).click();
  // The analysis tab says what the next run may scan, beside the button that starts it.
  await expect(page.getByText('예산 1 TiB · 약 $5')).toBeVisible();

  await page.getByRole('button', { name: '소스 설정' }).click();
  const settings = page.getByRole('dialog', { name: 'Sample warehouse 설정' });
  await expect(settings.getByText('111122223333', { exact: true })).toBeVisible();
  await expect(settings.getByRole('button', { name: '저장', exact: true })).toBeInViewport({
    ratio: 1,
  });
  expect((await settings.boundingBox())!.height).toBeLessThan(680);
  await settings.screenshot({ path: test.info().outputPath('compact-settings.png') });
  await expect(settings.getByText(`knoria-${id}`, { exact: true })).toBeHidden();
  await settings.getByText('접속 상세 정보', { exact: true }).click();
  await expect(settings.getByText(`knoria-${id}`, { exact: true })).toBeVisible();
  await settings.getByText('접속 상세 정보', { exact: true }).click();
  await expect(settings.getByText('sample_sales', { exact: true })).toBeVisible();

  const section = settings.getByRole('region', { name: '분석 예산' });
  await section.getByRole('button', { name: '5 TiB' }).click();
  await expect(section.getByText('약 $25')).toBeVisible();
  await section.getByRole('button', { name: '저장' }).click();
  await expect(section.getByRole('status')).toHaveText('저장했습니다');
  expect(saved).toEqual([{ analysis_budget_bytes: 5 * TIB }]);
  await expect(section.getByText(/이 소스에 정한 값입니다/)).toBeVisible();

  await settings.getByRole('button', { name: '닫기' }).click();
  await expect(settings).toBeHidden();
  await expect(page.getByText('예산 5 TiB · 약 $25')).toBeVisible();
});

test("a source's settings open from its gear on the databases list, and close back to it", async ({
  page,
  request,
}) => {
  const made = await request.post('/api/projects', { data: { name: NAME, description: '' } });
  const { id } = await made.json();
  test.info().annotations.push({ type: 'project', description: id });
  await sourceOf(page, id);
  await page.setViewportSize({ width: 1440, height: 900 });

  await page.goto(`/projects/${id}?open=databases`);
  const list = page.getByRole('dialog', { name: '데이터베이스' });
  const gear = list.getByRole('button', { name: 'Sample warehouse 설정' });
  const open = list.getByRole('button', { name: '분석·지식 보기' });
  await expect(gear).toBeVisible();
  // Beside the way into the source, and as tall as it.
  const [gearBox, openBox] = [await gear.boundingBox(), await open.boundingBox()];
  expect(gearBox!.height).toBeCloseTo(openBox!.height, 0);
  expect(gearBox!.x).toBeLessThan(openBox!.x);

  await gear.click();
  const settings = page.getByRole('dialog', { name: 'Sample warehouse 설정' });
  await expect(settings.getByText('111122223333', { exact: true })).toBeVisible();
  await expect(settings.getByRole('region', { name: '분석 예산' })).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(settings.getByRole('button', { name: '저장', exact: true })).toBeInViewport({
    ratio: 1,
  });
  expect(await settings.evaluate((element) => element.scrollWidth <= element.clientWidth)).toBe(
    true,
  );
  await settings.screenshot({ path: test.info().outputPath('compact-settings-mobile.png') });
  await page.setViewportSize({ width: 1440, height: 900 });
  await settings.getByRole('button', { name: '닫기' }).click();
  await expect(settings).toBeHidden();
  // Closing leaves the list as it was, the focus back on the gear that opened it.
  await expect(gear).toBeFocused();
  await expect(open).toBeVisible();

  // From the keyboard too, and Escape closes it the same way.
  await page.keyboard.press('Enter');
  await expect(settings).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(settings).toBeHidden();
  await expect(gear).toBeFocused();
  await expect(list).toBeVisible();
});
