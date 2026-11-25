import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, vi } from 'vitest';
import { GIB, TIB } from '../../lib/budget';
import type { AnalysisBudget, Source, SourceView } from '../../lib/sources';
import { waitUntil } from '../../test-wait';
import { SourceSettingsDialog } from './SourceSettingsDialog';

const budget = (over: Partial<AnalysisBudget> = {}): AnalysisBudget => ({
  bytes: TIB,
  is_default: true,
  default_bytes: TIB,
  min_bytes: 10 * GIB,
  max_bytes: 10 * TIB,
  ...over,
});

const base = {
  id: 's1',
  project_id: 'p1',
  name: 'Sample warehouse',
  status: 'ready' as const,
  created_at: '2026-01-02T03:04:00Z',
  updated_at: '2026-01-03T03:04:00Z',
  capture: { captured_at: '2026-01-03T03:04:00Z', table_count: 4, catalog_key: 'k' },
  last_error: '',
  created_by: 'sample-owner',
  analysis_budget_bytes: null,
  settings_changed_by: '',
  settings_changed_at: null,
};

const view = (source: Source, over: Partial<AnalysisBudget> = {}): SourceView => ({
  ...source,
  analysis_budget: budget(over),
});

const glue = view({
  ...base,
  kind: 'athena_glue',
  config: {
    role_arn: 'arn:aws:iam::111122223333:role/SampleReader',
    region: 'ap-northeast-2',
    table_bucket: '',
    catalog: '',
    connection: 'glue',
    databases: ['sample_sales', 'sample_ref'],
    workgroup: 'sample-wg',
    output_location: 's3://sample-results/athena/',
  },
});

const csv = view({
  ...base,
  kind: 'csv_upload',
  config: {
    glue_database: 'knoria_sample',
    tables: [
      {
        table_name: 'orders',
        upload_id: 'u1',
        file_name: 'orders-sample.csv',
        spec: { table_name: 'orders', columns: [] },
        encoding: 'utf-8',
        delimiter: ',',
        status: 'ready',
        lossy_rows: {},
        error: '',
        imported_at: '2026-01-02T05:00:00Z',
      },
    ],
  },
});

const copy = view({
  ...base,
  kind: 'warehouse_copy',
  config: { import_id: 'import-sample', glue_database: 'kcopy_import_sample' },
});

type Call = { url: string; method: string; body: unknown };

function show(
  source: SourceView,
  {
    canEdit = true,
    canManage = true,
    onDeleted,
  }: { canEdit?: boolean; canManage?: boolean; onDeleted?: () => void } = {},
) {
  const calls: Call[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const body = init?.body ? JSON.parse(String(init.body)) : undefined;
      calls.push({ url, method: init?.method ?? 'GET', body });
      if (url.endsWith('/athena-glue/trust')) return Response.json({ external_id: 'knoria-p1' });
      if (init?.method === 'DELETE') return new Response(null, { status: 204 });
      if (url.endsWith('/settings')) {
        const set = body.analysis_budget_bytes as number | null;
        return Response.json({
          ...source,
          analysis_budget_bytes: set,
          settings_changed_by: 'sample-owner',
          settings_changed_at: '2026-01-04T00:00:00Z',
          analysis_budget: budget(
            set === null ? {} : { bytes: set, is_default: false, default_bytes: TIB },
          ),
        });
      }
      return Response.json({ sources: [source] });
    }),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <SourceSettingsDialog
        projectId="p1"
        source={source}
        open
        onClose={() => {}}
        canEdit={canEdit}
        canManage={canManage}
        onDeleted={onDeleted}
      />
    </QueryClientProvider>,
  );
  return calls;
}

const section = (name: string) => screen.getByRole('region', { name });
const row = (within: HTMLElement, label: string) =>
  (Array.from(within.querySelectorAll('dt')).find((dt) => dt.textContent === label)
    ?.nextElementSibling ?? null) as HTMLElement | null;

afterEach(() => vi.unstubAllGlobals());

test("a connected warehouse's settings show how it is reached, the External ID as the connect dialog does", async () => {
  show(glue);
  const connection = section('연결 정보');
  expect(row(connection, 'AWS 계정')).toHaveTextContent('111122223333');
  expect(row(connection, 'IAM 역할 ARN')).toHaveTextContent(
    'arn:aws:iam::111122223333:role/SampleReader',
  );
  expect(row(connection, '리전')).toHaveTextContent('ap-northeast-2');
  expect(row(connection, 'Glue 데이터베이스')).toHaveTextContent('sample_salessample_ref');
  expect(row(connection, 'Athena 워크그룹')).toHaveTextContent('sample-wg');
  expect(row(connection, '쿼리 결과 위치')).toHaveTextContent('s3://sample-results/athena/');
  await userEvent.click(within(connection).getByText('접속 상세 정보'));
  expect(await within(connection).findByText('knoria-p1')).toBeVisible();
  await userEvent.click(screen.getByText('기록', { exact: true }));
  expect(row(section('기록'), '연결한 때')).toHaveTextContent('sample-owner');
});

test('a reader who may not see the role is told so, not shown blanks', () => {
  const hidden = view({
    ...glue,
    config: { ...glue.config, role_arn: '', region: '', workgroup: '', output_location: '' },
  } as Source);
  const calls = show(hidden, { canEdit: false, canManage: false });
  const connection = section('연결 정보');
  expect(row(connection, 'IAM 역할 ARN')).toBeNull();
  expect(within(connection).getByText(/편집자 이상만/)).toBeInTheDocument();
  expect(row(connection, 'Glue 데이터베이스')).toHaveTextContent('sample_sales');
  expect(calls.some((c) => c.url.endsWith('/trust'))).toBe(false);
});

test("a CSV source's settings list its database and each file with when it was uploaded", async () => {
  show(csv);
  const connection = section('연결 정보');
  expect(row(connection, 'Glue 데이터베이스')).toHaveTextContent('knoria_sample');
  await userEvent.click(within(connection).getByText('파일 목록 · 1개'));
  const file = within(connection).getByRole('row', { name: /orders-sample\.csv/ });
  expect(within(file).getByText('orders')).toBeInTheDocument();
  expect(within(file).getAllByRole('cell')[2].textContent).not.toBe('');
});

test("a copied warehouse's settings show the copy's database and its import", () => {
  show(copy);
  const connection = section('연결 정보');
  expect(row(connection, '연결 방식')).toHaveTextContent('복사본');
  expect(row(connection, '복사본 Glue 데이터베이스')).toHaveTextContent('kcopy_import_sample');
  expect(row(connection, '가져오기 ID')).toHaveTextContent('import-sample');
  expect(row(connection, '복사본을 연결한 때')).not.toBeNull();
});

test('an owner picks a budget, sees its estimate, and saves it', async () => {
  const user = userEvent.setup();
  const calls = show(glue);
  const budgetSection = section('분석 예산');
  expect(within(budgetSection).getByText('약 $5')).toBeInTheDocument();
  expect(within(budgetSection).getByRole('button', { name: '저장' })).toBeDisabled();

  await user.click(within(budgetSection).getByRole('button', { name: '2 TiB' }));
  expect(within(budgetSection).getByRole('button', { name: '2 TiB' })).toHaveAttribute(
    'aria-pressed',
    'true',
  );
  expect(within(budgetSection).getByText('약 $10')).toBeInTheDocument();
  await user.click(within(budgetSection).getByRole('button', { name: '저장' }));

  expect(await within(budgetSection).findByRole('status')).toHaveTextContent('저장했습니다');
  const saved = calls.find((c) => c.method === 'PATCH');
  expect(saved?.url).toBe('/api/projects/p1/sources/s1/settings');
  expect(saved?.body).toEqual({ analysis_budget_bytes: 2 * TIB });
});

test('a budget typed out of range is not saved, and the range is said', async () => {
  const user = userEvent.setup();
  show(glue);
  const budgetSection = section('분석 예산');
  const amount = within(budgetSection).getByRole('spinbutton');
  await user.clear(amount);
  await user.type(amount, '5');
  await user.selectOptions(within(budgetSection).getByRole('combobox'), 'GiB');
  expect(within(budgetSection).getByText('10 GiB에서 10 TiB 사이로 정해 주세요.')).toBeVisible();
  expect(within(budgetSection).getByRole('button', { name: '저장' })).toBeDisabled();

  await user.clear(amount);
  await user.type(amount, '250');
  expect(within(budgetSection).getByText('약 $1.22')).toBeInTheDocument();
  expect(within(budgetSection).getByRole('button', { name: '저장' })).toBeEnabled();
});

test('a budget set for the source is put back to the default', async () => {
  const user = userEvent.setup();
  const set = view({ ...glue, analysis_budget_bytes: 5 * TIB } as Source, {
    bytes: 5 * TIB,
    is_default: false,
  });
  const calls = show(set);
  const budgetSection = section('분석 예산');
  expect(within(budgetSection).getByText(/이 소스에 정한 값입니다 \(기본값 1 TiB\)/)).toBeVisible();

  await user.click(within(budgetSection).getByRole('button', { name: '기본값으로 (1 TiB)' }));

  expect(await within(budgetSection).findByRole('status')).toHaveTextContent('저장했습니다');
  expect(calls.find((c) => c.method === 'PATCH')?.body).toEqual({ analysis_budget_bytes: null });
  expect(within(budgetSection).getByRole('spinbutton')).toHaveValue(1);
});

test('one who is not an owner reads the budget and cannot change it', () => {
  show(glue, { canEdit: true, canManage: false });
  const budgetSection = section('분석 예산');
  expect(within(budgetSection).getByText('1 TiB')).toBeInTheDocument();
  expect(within(budgetSection).getByText(/프로젝트 소유자만 바꿀 수 있습니다/)).toBeVisible();
  expect(within(budgetSection).queryByRole('button')).toBeNull();
  expect(within(budgetSection).queryByRole('spinbutton')).toBeNull();
});

test('current-account settings show the region and query target without role or External ID', () => {
  show(
    view({ ...glue, config: { ...glue.config, account_mode: 'current', role_arn: '' } } as Source),
  );
  const connection = section('연결 정보');
  expect(row(connection, 'AWS 계정')).toHaveTextContent('현재 AWS 계정');
  expect(row(connection, '리전')).toHaveTextContent('ap-northeast-2');
  expect(row(connection, 'IAM 역할 ARN')).toBeNull();
  expect(row(connection, 'External ID')).toBeNull();
  expect(row(connection, 'Athena 워크그룹')).toHaveTextContent('sample-wg');
  expect(row(connection, '쿼리 결과 위치')).toHaveTextContent('s3://sample-results/athena/');
});

test('an owner deletes a source only after typing its name, and is taken back to the sources', async () => {
  const deleted = vi.fn();
  const calls = show(csv, { onDeleted: deleted });
  const remove = section('소스 삭제');
  await userEvent.click(within(remove).getByRole('button', { name: '소스 삭제…' }));
  // What goes, for an upload: its files and data too; another source's knowledge stays.
  expect(remove).toHaveTextContent('업로드한 파일과 가져온 데이터도 함께 지웁니다.');
  const submit = within(remove).getByRole('button', { name: '소스 삭제' });
  expect(submit).toBeDisabled();
  await userEvent.type(within(remove).getByRole('textbox'), 'Sample');
  expect(submit).toBeDisabled();
  await userEvent.type(within(remove).getByRole('textbox'), ' warehouse');
  await userEvent.click(submit);
  await waitUntil(() => expect(deleted).toHaveBeenCalledOnce());
  expect(calls.find((c) => c.method === 'DELETE')?.url).toBe('/api/projects/p1/sources/s1');
});

test('a connected source says only its connection goes', async () => {
  show(glue, { onDeleted: () => {} });
  const remove = section('소스 삭제');
  await userEvent.click(within(remove).getByRole('button', { name: '소스 삭제…' }));
  expect(remove).toHaveTextContent('연결된 데이터베이스는 그대로 두고 연결만 끊습니다.');
});

test('those who are not owners, and a copied source, have no delete', () => {
  show(csv, { canManage: false, onDeleted: () => {} });
  expect(screen.queryByRole('region', { name: '소스 삭제' })).toBeNull();
});

test('a copied source has no delete here', () => {
  show(copy, { onDeleted: () => {} });
  expect(screen.queryByRole('region', { name: '소스 삭제' })).toBeNull();
});
