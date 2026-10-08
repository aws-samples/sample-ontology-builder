import { expect, test } from '@playwright/test';

test('every Athena connection offers current or external AWS accounts', async ({
  page,
  request,
}) => {
  const made = await request.post('/api/projects', { data: { name: 'e2e current account' } });
  const { id } = await made.json();
  await page.route(`**/api/projects/${id}/sources/athena-glue/databases`, async (route) => {
    expect(route.request().postDataJSON()).toMatchObject({ account_mode: 'current', role_arn: '' });
    await route.fulfill({
      json: {
        databases: ['allowed_db'],
        workgroup: 'knoria-copy',
        output_location: 's3://results/project/',
      },
    });
  });
  await page.goto(`/projects/${id}`);
  await page.getByRole('button', { name: '데이터베이스 연결', exact: true }).click();
  const dialog = page.getByRole('dialog');
  for (const [method, field, value] of [
    ['AWS Glue Data Catalog', '', ''],
    ['S3 Tables', 'S3 테이블 버킷', 'our-lake'],
    ['JDBC', 'Athena 카탈로그', 'postgres'],
    ['커스텀 커넥터', 'Athena 카탈로그', 'custom'],
  ]) {
    await dialog.getByRole('button', { name: new RegExp(method!) }).click();
    await expect(dialog.getByRole('button', { name: /현재 AWS 계정/ })).toBeVisible();
    await expect(dialog.getByRole('button', { name: /다른 AWS 계정/ })).toBeVisible();
    await dialog.getByRole('button', { name: /현재 AWS 계정/ }).click();
    await expect(dialog.getByLabel('IAM 역할 ARN')).toHaveCount(0);
    await expect(dialog.getByText('External ID', { exact: true })).toHaveCount(0);
    if (field) await dialog.getByLabel(field).fill(value!);
    await dialog.getByRole('button', { name: '목록 가져오기', exact: true }).click();
    await expect(dialog.getByLabel('allowed_db')).toBeChecked();
    await expect(dialog.getByLabel('Athena workgroup')).toHaveValue('knoria-copy');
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
  const made = await request.post('/api/projects', { data: { name: 'e2e many databases' } });
  const { id } = await made.json();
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
  expect((await list.boundingBox())!.height).toBeLessThanOrEqual(260);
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
