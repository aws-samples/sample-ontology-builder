import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { vi } from 'vitest';
import { csvApi, type CsvPreview, type CsvReimport, type Source } from '../../lib/sources';
import { CsvReimportDialog } from './CsvReimportDialog';

vi.mock('../../lib/sources', async (original) => {
  const actual = await original<typeof import('../../lib/sources')>();
  const preview = (file: File): CsvPreview => ({
    upload_id: `u-${file.name}`,
    file_name: file.name,
    size: file.size,
    encoding: 'utf-8',
    delimiter: ',',
    spec: {
      table_name: file.name.replace('.csv', ''),
      columns: [{ name: 'amount', type: 'decimal', source_name: 'amount' }],
    },
    rows: [['1.50']],
  });
  return {
    ...actual,
    csvApi: {
      ...actual.csvApi,
      upload: vi.fn(async (_p: string, file: File) => preview(file)),
      reimportTables: vi.fn(),
    },
  };
});

type CsvSource = Extract<Source, { kind: 'csv_upload' }>;

const table = (name: string, status: 'ready' | 'importing' = 'ready', type = 'double') => ({
  table_name: name,
  upload_id: `kept-${name}`,
  file_name: `${name}.csv`,
  spec: {
    table_name: name,
    columns: [
      { name: 'id', type: 'bigint', source_name: 'id' },
      { name: 'amount', type, source_name: 'amount' },
    ],
  },
  encoding: 'utf-8',
  delimiter: ',',
  status,
  lossy_rows: {},
  error: '',
  imported_at: '2026-11-01T00:00:00Z',
});

const source = (
  status: Source['status'],
  updated: string,
  tables = [table('orders'), table('stores'), table('events')],
) =>
  ({
    id: 's1',
    project_id: 'p1',
    name: 'Shop files',
    kind: 'csv_upload',
    status,
    created_at: '',
    updated_at: updated,
    capture: null,
    last_error: '',
    created_by: '',
    analysis_budget_bytes: null,
    settings_changed_by: '',
    settings_changed_at: null,
    config: { glue_database: 'db', tables },
  }) as unknown as CsvSource;

const wrap = (node: ReactNode) => (
  <QueryClientProvider client={new QueryClient()}>{node}</QueryClientProvider>
);

test('files uploaded again go to their tables, start the re-import, and show each outcome', async () => {
  const user = userEvent.setup();
  const before = source('ready', '2026-12-01T00:00:00Z');
  const answer: CsvReimport = {
    source: source('importing', '2026-12-05T00:00:00Z', [
      table('orders', 'importing', 'decimal'),
      table('stores'),
      table('events'),
    ]),
    started: true,
    knowledge_version: null,
    tables: [
      { table_name: 'orders', outcome: 'reimporting', reason: '', columns: { amount: 'decimal' } },
      {
        table_name: 'stores',
        outcome: 'refused',
        reason: 'stores: 파일의 컬럼이 처음 가져온 때와 다릅니다 (전에는 id, amount).',
        columns: {},
      },
      { table_name: 'events', outcome: 'unchanged', reason: '', columns: {} },
    ],
  };
  vi.mocked(csvApi.reimportTables).mockResolvedValue(answer);
  const { rerender } = render(
    wrap(<CsvReimportDialog projectId="p1" source={before} open onClose={() => {}} />),
  );
  const dialog = screen.getByRole('dialog', { name: '테이블 다시 가져오기' });
  fireEvent.drop(within(dialog).getByText(/CSV 파일을 끌어 놓거나/), {
    dataTransfer: {
      files: [new File(['amount\n1.5'], 'orders.csv'), new File(['amount'], 'stores_2024.csv')],
    },
  });

  // The preview's table name finds its table; a name the source has not is chosen by hand.
  const orders = await within(dialog).findByRole('listitem', { name: 'orders.csv' });
  expect(await within(orders).findByLabelText('orders.csv의 대상 테이블')).toHaveValue('orders');
  const stores = within(dialog).getByRole('listitem', { name: 'stores_2024.csv' });
  const pick = await within(stores).findByLabelText('stores_2024.csv의 대상 테이블');
  expect(pick).toHaveValue('');
  expect(within(stores).getByText(/stores_2024 테이블이 없습니다/)).toBeInTheDocument();
  expect(within(pick).getByRole('option', { name: 'orders' })).toBeDisabled();
  await user.selectOptions(pick, 'stores');
  expect(within(dialog).getByText(/파일을 고르지 않은 테이블 1개\(events\)/)).toBeInTheDocument();

  await user.click(within(dialog).getByRole('button', { name: '다시 가져오기 시작' }));
  expect(csvApi.reimportTables).toHaveBeenCalledExactlyOnceWith('p1', 's1', {
    orders: 'u-orders.csv',
    stores: 'u-stores_2024.csv',
  });

  // Until the record read again catches up, the answer's source says how it stands.
  expect(await within(dialog).findByText(/다시 가져오는 중입니다/)).toBeInTheDocument();
  const outcomes = within(dialog).getByRole('list', { name: '테이블별 결과' });
  const reimported = within(outcomes).getByRole('listitem', { name: 'orders' });
  expect(within(reimported).getByText('다시 가져오는 중')).toBeInTheDocument();
  const changed = within(reimported).getByRole('list', { name: '타입이 바뀌는 컬럼' });
  expect(changed).toHaveTextContent('amount실수소수(정확한 값)');
  const refused = within(outcomes).getByRole('listitem', { name: 'stores' });
  expect(within(refused).getByText('그대로 둠')).toBeInTheDocument();
  expect(refused).toHaveTextContent('처음 가져온 때와 다릅니다');
  expect(
    within(within(outcomes).getByRole('listitem', { name: 'events' })).getByText('바뀌는 것 없음'),
  ).toBeInTheDocument();

  // The live record, once the import is done.
  rerender(
    wrap(
      <CsvReimportDialog
        projectId="p1"
        source={source('ready', '2026-12-05T00:05:00Z', [
          table('orders', 'ready', 'decimal'),
          table('stores'),
          table('events'),
        ])}
        open
        onClose={() => {}}
      />,
    ),
  );
  expect(within(dialog).getByText('다시 가져오기를 마쳤습니다.')).toBeInTheDocument();
  expect(within(reimported).getByText('다시 가져옴')).toBeInTheDocument();
});

test('nothing to change says so, with the knowledge version that matched the types', async () => {
  const user = userEvent.setup();
  const kept = source('ready', '2026-12-01T00:00:00Z');
  vi.mocked(csvApi.reimportTables).mockResolvedValue({
    source: kept,
    started: false,
    knowledge_version: 42,
    tables: ['orders', 'stores', 'events'].map((name) => ({
      table_name: name,
      outcome: 'unchanged' as const,
      reason: '',
      columns: {},
    })),
  });
  render(wrap(<CsvReimportDialog projectId="p1" source={kept} open onClose={() => {}} />));
  // No file given: each table is read from its kept upload.
  expect(screen.getByText(/파일을 고르지 않은 테이블 3개/)).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: '다시 가져오기 시작' }));
  expect(csvApi.reimportTables).toHaveBeenLastCalledWith('p1', 's1', {});
  expect(await screen.findByText(/바뀌는 테이블이 없어/)).toBeInTheDocument();
  expect(screen.getByText(/버전 42/)).toBeInTheDocument();
});

test('a source still importing cannot start another', () => {
  render(
    wrap(
      <CsvReimportDialog
        projectId="p1"
        source={source('importing', '2026-12-01T00:00:00Z')}
        open
        onClose={() => {}}
      />,
    ),
  );
  expect(screen.getByRole('button', { name: '다시 가져오기 시작' })).toBeDisabled();
  expect(screen.getByRole('status')).toHaveTextContent('지금 가져오는 중');
});
