import { expect, test } from '@playwright/test';
import type { FilePreview, FileTableInput, SourceView } from '../src/lib/sources';

let projectToRemove: string | undefined;
test.afterEach(async ({ request }) => {
  if (projectToRemove) {
    const removed = await request.delete(`/api/projects/${projectToRemove}`, {
      data: { confirm: 'e2e file sources' },
    });
    projectToRemove = undefined;
    expect(removed.ok()).toBe(true);
  }
});

test('CSV and JSON child tables are confirmed together in the file upload dialog', async ({
  page,
  request,
}) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  const made = await request.post('/api/projects', { data: { name: 'e2e file sources' } });
  const { id } = await made.json();
  projectToRemove = id;
  let imported: SourceView | undefined;
  let submitted: { name: string; tables: FileTableInput[] } | undefined;
  const files = new Map<string, string>();
  const polls = new Map<string, number>();
  const previews = new Map<string, FilePreview>();
  await page.route(`**/api/projects/${id}/file-uploads`, async (route) => {
    // A file is its name, or with source context on, its name and where it was picked from.
    const { files: picked } = route.request().postDataJSON() as {
      files: (string | { name: string })[];
    };
    const names = picked.map((file) => (typeof file === 'string' ? file : file.name));
    const uploadId = `upload-${files.size}`;
    files.set(uploadId, names[0]);
    const origin = new URL(route.request().url()).origin;
    await route.fulfill({
      json: {
        uploads: [
          {
            upload_id: uploadId,
            file_name: names[0],
            url: `${origin}/file-test-upload/${uploadId}`,
          },
        ],
      },
    });
  });
  await page.route('**/file-test-upload/*', (route) => route.fulfill({ status: 200, body: '' }));
  await page.route(`**/api/projects/${id}/file-uploads/*/preview`, async (route) => {
    const uploadId = new URL(route.request().url()).pathname.split('/').at(-2)!;
    const fileName = files.get(uploadId)!;
    const json = fileName.endsWith('.json');
    const preview: FilePreview = {
      upload_id: uploadId,
      file_name: fileName,
      status: 'ready',
      format: json ? 'json' : 'csv',
      size: 50,
      encoding: 'utf-8',
      delimiter: json ? '' : ',',
      error: '',
      tables: (json ? ['orders', 'orders_items'] : ['accounts']).map((name, index) => ({
        spec: {
          table_name: name,
          columns: Array.from({ length: 30 }, (_, column) => ({
            name: column ? `long_column_${column}_${'name_'.repeat(8)}` : 'id',
            type: 'string',
            source_name: `source_${column}_${'original_'.repeat(12)}`,
          })),
        },
        rows: [Array.from({ length: 30 }, () => 'unbroken_sample_'.repeat(30))],
        row_count: 1,
        parent_key: index ? 'parent' : null,
        json_input: json ? { table_key: index ? 'child' : 'parent', revision: 'checked' } : null,
      })),
    };
    previews.set(uploadId, preview);
    const count = polls.get(uploadId) ?? 0;
    polls.set(uploadId, count + 1);
    await route.fulfill({
      json: json && count === 0 ? { ...preview, status: 'preparing', tables: [] } : preview,
    });
  });
  await page.route(`**/api/projects/${id}/file-sources`, async (route) => {
    submitted = route.request().postDataJSON() as typeof submitted;
    const now = new Date().toISOString();
    imported = {
      id: 'source-files',
      project_id: id,
      kind: 'file_upload',
      name: submitted!.name,
      status: 'ready',
      created_at: now,
      updated_at: now,
      created_by: 'e2e',
      last_error: '',
      analysis_budget_bytes: null,
      settings_changed_by: '',
      settings_changed_at: null,
      capture: { captured_at: now, table_count: 3, catalog_key: 'catalog' },
      config: {
        format_version: 1,
        revision: 2,
        import_id: 'attempt',
        glue_database: 'knoria_files',
        tables: submitted!.tables.map((table) => ({
          table_name: table.spec.table_name,
          upload_id: table.upload_id,
          spec: table.spec,
          file_name: files.get(table.upload_id)!,
          encoding: 'utf-8',
          delimiter: '',
          status: 'ready',
          lossy_rows: {},
          error: '',
          imported_at: now,
        })),
      },
      analysis_budget: {
        bytes: 1024 ** 3,
        is_default: true,
        default_bytes: 1024 ** 3,
        min_bytes: 1,
        max_bytes: 1024 ** 4,
      },
    };
    await route.fulfill({ status: 201, json: imported });
  });
  await page.route(`**/api/projects/${id}/sources`, (route) =>
    route.fulfill({ json: { sources: imported ? [imported] : [] } }),
  );
  await page.route(`**/api/projects/${id}/sources/source-files`, (route) =>
    route.fulfill({ json: imported }),
  );
  await page.route(`**/api/projects/${id}/sources/source-files/analyses`, (route) =>
    route.fulfill({ json: { analyses: [] } }),
  );
  await page.route(`**/api/projects/${id}/sources/source-files/catalog`, (route) =>
    route.fulfill({
      json: { captured_at: new Date().toISOString(), databases: ['knoria_files'], tables: [] },
    }),
  );

  await page.goto(`/projects/${id}`);
  await page.getByRole('button', { name: '파일 올리기', exact: true }).click();
  const dialog = page.getByRole('dialog');
  // The data files' input, not the description materials' beside it.
  await dialog.locator('input[type=file][accept*=".csv"]').setInputFiles([
    { name: 'orders.json', mimeType: 'application/json', buffer: Buffer.from('[{"items":[1]}]') },
    { name: 'accounts.csv', mimeType: 'text/csv', buffer: Buffer.from('id\none\n') },
  ]);
  await expect(dialog.getByText('orders에 연결된 하위 테이블')).toBeVisible();
  await dialog
    .getByLabel('orders의 테이블 이름', { exact: true })
    .fill(`orders_${'long_'.repeat(20)}`);
  expect(await dialog.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  await expect(dialog.getByRole('button', { name: '테이블 3개 가져오기' })).toBeInViewport();
  await dialog.getByRole('button', { name: '컬럼 보기', exact: true }).first().click();
  const columns = page.getByRole('dialog', { name: '컬럼 보기', exact: true });
  await expect(columns).toBeVisible();
  expect(await columns.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  const editor = columns.locator('.csv-table-editor');
  expect(await editor.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  await columns.getByLabel('id 타입').selectOption('bigint');
  await columns.getByRole('button', { name: '닫기', exact: true }).click();
  await expect(columns).not.toBeVisible();
  await expect(dialog.locator('.csv-files table')).toHaveCount(0);
  await dialog.getByLabel('소스 이름').fill('Files together');
  await dialog.getByRole('button', { name: '테이블 3개 가져오기' }).click();
  await expect.poll(() => submitted?.tables.length).toBe(3);
  expect(submitted!.tables.filter((table) => table.json_input)).toHaveLength(2);
  expect(submitted!.tables[0].spec.columns[0].type).toBe('bigint');
  await expect(page.getByText(/파일 2개.*테이블 3개/)).toBeVisible();
  await page.getByRole('tab', { name: '분석', exact: true }).click();
  // The files beside one list of the tables, filtered by stage (0fc38277).
  const stages = page.locator('.analysis-flow-filters > button');
  await expect(page.locator('.analysis-flow-column')).toHaveCount(1);
  await expect(stages).toHaveCount(4);
  await expect(page.locator('[data-column="files"] li')).toHaveCount(2);
  await expect(page.locator('.source-tab-panel > .csv-imports')).toHaveCount(0);
  await page.getByRole('button', { name: '파일 관리', exact: true }).click();
  const management = page.getByRole('dialog', { name: '파일 관리', exact: true });
  await expect(management.getByText('orders.json', { exact: true })).toBeVisible();
  await expect(management.getByText('accounts.csv', { exact: true })).toBeVisible();
  await management.getByRole('button', { name: '닫기', exact: true }).click();
  await expect(management).not.toBeVisible();
  await expect(stages).toHaveCount(4);
});
