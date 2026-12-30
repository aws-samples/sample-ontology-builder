import { expect, test, type APIRequestContext } from '@playwright/test';

// Each project made here is deleted after its test: later specs read an empty list.
const made: { id: string; name: string }[] = [];

test.afterEach(async ({ request }) => {
  for (const project of made.splice(0)) await deleted(request, project);
});

async function deleted(request: APIRequestContext, project: { id: string; name: string }) {
  const gone = await request.delete(`/api/projects/${project.id}`, {
    data: { confirm: project.name },
  });
  expect(gone.ok()).toBe(true);
}

const analysisBudget = {
  bytes: 1024 ** 4,
  default_bytes: 1024 ** 4,
  is_default: true,
  min_bytes: 10 * 1024 ** 3,
  max_bytes: 10 * 1024 ** 4,
};

test('every Athena connection offers current or external AWS accounts', async ({
  page,
  request,
}, testInfo) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const created = await request.post('/api/projects', { data: { name: 'e2e current account' } });
  const { id } = await created.json();
  made.push({ id, name: 'e2e current account' });
  await page.route(`**/api/projects/${id}/sources/athena-glue/databases`, async (route) => {
    expect(route.request().postDataJSON()).toMatchObject({ account_mode: 'current', role_arn: '' });
    await route.fulfill({
      json: {
        databases: ['allowed_db'],
        workgroup: 'knoria-copy',
        output_location: 's3://results/project/',
        analysis_budget: analysisBudget,
        can_manage_budget: true,
      },
    });
  });
  await page.goto(`/projects/${id}`);
  await page.getByRole('button', { name: '데이터베이스 연결', exact: true }).click();
  const dialog = page.getByRole('dialog');
  // A relational DB opens on the DBs Knoria finds where its install makes connections
  // (ManagedConnect); this API makes none (discovery answers 404), so it opens on the
  // catalog made by hand.
  for (const [method, field, value] of [
    ['AWS Glue Data Catalog', '', ''],
    ['S3 Tables', 'S3 테이블 버킷', 'our-lake'],
    ['관계형 DB', 'Athena 카탈로그', 'postgres'],
  ]) {
    await dialog.getByRole('button', { name: new RegExp(method!) }).click();
    await expect(dialog.getByRole('button', { name: /현재 AWS 계정/ })).toBeVisible();
    const other = dialog.getByRole('button', { name: /다른 AWS 계정/ });
    await expect(other).toBeVisible();
    // What a choice means stands under its name.
    const name = (await other.locator('strong').boundingBox())!;
    const caption = (await other.locator('span').boundingBox())!;
    expect(caption.y).toBeGreaterThanOrEqual(name.y + name.height);
    expect(caption.x).toBeCloseTo(name.x, 0);
    await dialog.getByRole('button', { name: /현재 AWS 계정/ }).click();
    await expect(dialog.getByLabel('IAM 역할 ARN')).toHaveCount(0);
    await expect(dialog.getByText('External ID', { exact: true })).toHaveCount(0);
    if (field) await dialog.getByLabel(field).fill(value!);
    await dialog.getByRole('button', { name: '목록 가져오기', exact: true }).click();
    await expect(dialog.getByLabel('allowed_db')).toBeChecked();
    await expect(dialog.getByLabel('Athena workgroup')).toHaveValue('knoria-copy');
    if (method === 'AWS Glue Data Catalog') {
      await expect(dialog.getByRole('searchbox')).toHaveCount(0);
      // Both read in one moment: the dialog may still be moving as its list comes in.
      const refresh = await dialog.getByRole('button', { name: '목록 새로고침' }).elementHandle();
      const apart = await dialog
        .getByLabel('리전', { exact: true })
        .evaluate(
          (region, other) =>
            region.getBoundingClientRect().bottom -
            (other as Element).getBoundingClientRect().bottom,
          refresh,
        );
      expect(Math.abs(apart)).toBeLessThan(2);
      await dialog.evaluate((element) => {
        element.scrollTop = 0;
      });
      await dialog.screenshot({ path: testInfo.outputPath('compact-connect.png') });
      await expect(dialog.getByRole('button', { name: '연결하고 가져오기' })).toBeInViewport({
        ratio: 1,
      });
    }
    const budget = dialog.getByRole('group', { name: '분석 예산', exact: true });
    await expect(budget.getByLabel('한 번의 분석이 읽을 수 있는 양')).toHaveValue('1');
    await budget.getByRole('button', { name: '100 GiB', exact: true }).click();
    await expect(budget.getByLabel('한 번의 분석이 읽을 수 있는 양')).toHaveValue('100');
    await expect(budget.getByLabel('단위')).toHaveValue('GiB');
    if (method === 'AWS Glue Data Catalog') {
      await budget.screenshot({ path: testInfo.outputPath('initial-budget.png') });
    }
    await dialog.getByRole('button', { name: '이전', exact: true }).click();
    await dialog.getByRole('button', { name: /다른 AWS 계정/ }).click();
    await expect(dialog.getByLabel('IAM 역할 ARN')).toBeVisible();
    await expect(dialog.getByLabel('allowed_db')).toHaveCount(0);
    await dialog.getByRole('button', { name: '이전', exact: true }).click();
    await dialog.getByRole('button', { name: '이전', exact: true }).click();
  }
});

test('a large database list stays bounded and keeps selections while searching', async ({
  page,
  request,
}, testInfo) => {
  const created = await request.post('/api/projects', { data: { name: 'e2e many databases' } });
  const { id } = await created.json();
  made.push({ id, name: 'e2e many databases' });
  const databases = Array.from(
    { length: 1000 },
    (_, i) => `analytics_${String(i).padStart(4, '0')}`,
  );
  await page.route(`**/api/projects/${id}/sources/athena-glue/databases`, (route) =>
    route.fulfill({
      json: {
        databases,
        workgroup: 'analytics',
        output_location: 's3://results/project/',
        analysis_budget: analysisBudget,
        can_manage_budget: true,
      },
    }),
  );
  await page.goto(`/projects/${id}`);
  await page.getByRole('button', { name: '데이터베이스 연결', exact: true }).click();
  const dialog = page.getByRole('dialog');
  await dialog.getByRole('button', { name: /AWS Glue Data Catalog/ }).click();
  await dialog.getByRole('button', { name: /현재 AWS 계정/ }).click();
  await dialog.getByRole('button', { name: '목록 가져오기', exact: true }).click();
  const list = dialog.getByRole('group', { name: '데이터베이스' });
  await expect(list.getByRole('checkbox')).toHaveCount(50);
  await list.scrollIntoViewIfNeeded();
  expect(Math.round((await list.boundingBox())!.height)).toBeLessThanOrEqual(260);
  expect(await list.evaluate((element) => element.scrollHeight > element.clientHeight)).toBe(true);
  await dialog.getByLabel('analytics_0000', { exact: true }).check();
  await dialog.getByRole('button', { name: '다음 페이지' }).click();
  await dialog.getByLabel('analytics_0050', { exact: true }).check();
  await dialog
    .locator('.database-picker')
    .screenshot({ path: testInfo.outputPath('database-picker.png') });
  await dialog.getByRole('searchbox').fill('ANALYTICS_0999');
  await dialog.getByLabel('analytics_0999', { exact: true }).check();
  await dialog.getByRole('searchbox').clear();
  await dialog.getByLabel('선택한 항목만').check();
  await expect(list.getByRole('checkbox')).toHaveCount(3);
  await expect(dialog.getByLabel('analytics_0000', { exact: true })).toBeChecked();
  await expect(dialog.getByLabel('analytics_0050', { exact: true })).toBeChecked();
  await expect(dialog.getByLabel('analytics_0999', { exact: true })).toBeChecked();
});
