import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, vi } from 'vitest';
import type { AnalysisRun } from '../../lib/analyses';
import type { Source } from '../../lib/sources';
import { AnalysisProgress } from './AnalysisProgress';

const run = (extra: Partial<AnalysisRun>): AnalysisRun => ({
  id: 'r1',
  source_id: 's1',
  status: 'running',
  stage: 'interpret',
  budget_bytes: 10e9,
  scanned_bytes: 2e9,
  table_count: 4,
  profiled_done: 4,
  interpreted_done: 1,
  tables: [
    { database: 'dw', table: 'sales', status: 'profiled', scanned_bytes: 1, error: '' },
    { database: 'dw', table: 'users', status: 'partial', scanned_bytes: 1, error: '' },
  ],
  relationships: { join: 3 },
  interpreted: 0,
  metrics: 0,
  knowledge_version: null,
  started_at: new Date(Date.now() - 65_000).toISOString(),
  finished_at: null,
  error: '',
  ...extra,
});

const csv = (status: Source['status'], files: ('importing' | 'ready' | 'failed')[]): Source => ({
  id: 's1',
  project_id: 'p1',
  name: 'CSV',
  kind: 'csv_upload',
  status,
  created_at: '',
  updated_at: new Date().toISOString(),
  capture: null,
  last_error: '',
  created_by: '',
  analysis_budget_bytes: null,
  settings_changed_by: '',
  settings_changed_at: null,
  config: {
    glue_database: 'knoria_x',
    tables: files.map((state, i) => ({
      table_name: `t${i}`,
      upload_id: `u${i}`,
      file_name: `t${i}.csv`,
      spec: { table_name: `t${i}`, columns: [] },
      encoding: 'utf-8',
      delimiter: ',',
      status: state,
      lossy_rows: {},
      error: '',
      imported_at: null,
    })),
  },
});

function show(latest: AnalysisRun | null, source?: Source) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => Response.json({ analyses: latest ? [latest] : [] })),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AnalysisProgress projectId="p1" sourceId="s1" canEdit source={source} />
    </QueryClientProvider>,
  );
}

afterEach(() => vi.unstubAllGlobals());

test('a running analysis says which step it is on, how far, and for how long', async () => {
  show(run({}));
  expect(await screen.findByText('의미 해석 중 · 3/5단계')).toBeInTheDocument();
  expect(screen.getByText(/경과 1:0\d/)).toBeInTheDocument();
  const bar = screen.getByRole('progressbar', { name: '분석 진행률' });
  expect(Number(bar.getAttribute('aria-valuenow'))).toBeGreaterThan(50);
  const steps = screen.getAllByRole('listitem').filter((li) => li.dataset.state);
  expect(steps.map((li) => li.dataset.state).slice(0, 4)).toEqual([
    'done',
    'done',
    'active',
    'waiting',
  ]);
  expect(within(steps[2]).getByText('1/4개 해석')).toBeInTheDocument();
  expect(steps).toHaveLength(5);
  expect(within(steps[4]).getByText('완료')).toBeInTheDocument();
  expect(steps[4]).toHaveAttribute('data-state', 'waiting');
  expect(screen.queryByText(/예산보다/)).toBeNull();
});

test('a table error opens in a separate dialog and closes without hiding the analysis', async () => {
  const user = userEvent.setup();
  const error = "Could not read stream 'end_dt'.\nDetailed engine error.";
  show(
    run({
      tables: [{ database: 'dw', table: 'sales', status: 'partial', scanned_bytes: 1, error }],
    }),
  );
  await user.click(await screen.findByText('확인할 테이블'));
  await user.click(screen.getByRole('button', { name: '원문 오류' }));
  const dialog = screen.getByRole('dialog', { name: '원문 오류' });
  expect(within(dialog).getByText('dw.sales')).toBeInTheDocument();
  expect(within(dialog).getByLabelText('원문 오류').textContent).toBe(error);
  await user.click(within(dialog).getByRole('button', { name: '닫기' }));
  expect(screen.queryByRole('dialog', { name: '원문 오류' })).not.toBeInTheDocument();
  expect(screen.getByText('확인할 테이블')).toBeInTheDocument();
});

test('past its budget, an analysis says so and goes on', async () => {
  show(run({ scanned_bytes: 12e9 }));
  expect(
    await screen.findByText(/예산보다 .* 더 읽음 · 분석은 끝까지 진행합니다/),
  ).toBeInTheDocument();
});

test("a CSV source's import is the first step and has its own column beside the table stages", async () => {
  show(run({ status: 'succeeded' }), csv('importing', ['ready', 'importing', 'failed']));
  expect(await screen.findByText('가져오기 중 · 1/6단계')).toBeInTheDocument();
  expect(screen.getByText('1/3개 파일 · 실패 1개')).toBeInTheDocument();
  const tiles = within(screen.getByRole('region', { name: '파일' })).getAllByRole('listitem');
  expect(tiles.map((li) => li.dataset.state)).toEqual(['done', 'active', 'failed']);
  expect(tiles[0]).toHaveTextContent('t0.csv');
  expect(document.querySelectorAll('.analysis-flow-column')).toHaveLength(5);
});

test('imported files remain visible once table analysis has started', async () => {
  show(run({ stage: 'profile' }), csv('ready', ['ready', 'ready']));
  await screen.findByText('프로파일 중 · 2/6단계');
  const files = screen.getByRole('region', { name: '파일' });
  expect(within(files).getAllByRole('listitem')).toHaveLength(2);
  expect(within(files).getByText('t0.csv')).toBeInTheDocument();
  expect(document.querySelectorAll('.analysis-flow-column')).toHaveLength(5);
});

test('checks the engine turned away are counted beside the metrics, and said why', async () => {
  show(
    run({
      status: 'succeeded',
      stage: 'done',
      finished_at: new Date().toISOString(),
      unverified: { metrics: 2, key: 1 },
    }),
  );
  const fact = (await screen.findByText('확인 못 함')).closest('div') as HTMLElement;
  expect(within(fact).getByText('3')).toBeInTheDocument();
  expect(within(fact).getByText(/일시 오류/)).toBeInTheDocument();
});

test('a run with every check counted shows no unverified fact', async () => {
  show(run({ status: 'succeeded', stage: 'done', finished_at: new Date().toISOString() }));
  expect(await screen.findByText('지표')).toBeInTheDocument();
  expect(screen.queryByText('확인 못 함')).not.toBeInTheDocument();
  expect(screen.getByText('완료').closest('li')).toHaveAttribute('data-state', 'done');
});

test('a failed publish does not mark the final completion step as done', async () => {
  show(run({ status: 'failed', stage: 'publish' }));
  expect(await screen.findByText('분석 실패')).toBeInTheDocument();
  expect(screen.getByText('검증·적용').closest('li')).toHaveAttribute('data-state', 'failed');
  expect(screen.getByText('완료').closest('li')).toHaveAttribute('data-state', 'waiting');
});

test('a table the analysis could not read says so in words and a mark, not by its color alone', async () => {
  const { AnalysisFlow } = await import('./AnalysisFlow');
  const run = {
    status: 'running',
    stage: 'interpret',
    interpreted_done: 1,
    knowledge_version: null,
    tables: [
      { database: 'db', table: 'orders', status: 'profiled', scanned_bytes: 0, error: '' },
      { database: 'db', table: 'stores', status: 'failed', scanned_bytes: 0, error: 'x' },
    ],
  } as never;
  render(<AnalysisFlow tables={['db.orders', 'db.stores']} run={run} />);
  const failed = screen.getByRole('listitem', { name: 'stores · 실패' });
  expect(failed).toHaveTextContent('실패');
  expect(failed.querySelector('svg')).not.toBeNull();
  expect(failed.tabIndex).toBe(0);
});

test('stage lists retain tables as they progress and keep failures out of later stages', async () => {
  const { AnalysisFlow } = await import('./AnalysisFlow');
  const tables = ['dw.sales', 'dw.users', 'dw.orders'];
  const progress = run({
    tables: [],
    profiled_tables: tables,
    interpreted_tables: ['dw.sales'],
  });
  const { rerender } = render(<AnalysisFlow tables={tables} run={progress} />);
  const count = (name: string, total: number) => {
    const list = screen.getByRole('list', { name: `${name} ${total}` });
    expect(within(list).queryAllByRole('listitem')).toHaveLength(total);
    return list;
  };
  count('목록', 3);
  count('읽음', 3);
  count('해석됨', 1);
  count('지식', 0);

  rerender(
    <AnalysisFlow
      tables={tables}
      run={{
        ...progress,
        status: 'succeeded',
        stage: 'done',
        knowledge_version: 1,
        interpreted_tables: ['dw.sales', 'dw.orders'],
        tables: [
          { database: 'dw', table: 'users', status: 'failed', scanned_bytes: 0, error: 'x' },
        ],
      }}
    />,
  );
  count('목록', 3);
  count('읽음', 3);
  count('해석됨', 2);
  const knowledge = count('지식', 2);
  expect(within(knowledge).queryByText('users')).not.toBeInTheDocument();
  expect(screen.getAllByRole('listitem', { name: 'users · 실패' })).toHaveLength(1);
});

test('before an analysis starts, its budget and what it may cost are said beside the button', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => Response.json({ analyses: [] })),
  );
  const budget = {
    bytes: 2 * 1024 ** 4,
    is_default: false,
    default_bytes: 1024 ** 4,
    min_bytes: 10 * 1024 ** 3,
    max_bytes: 10 * 1024 ** 4,
  };
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AnalysisProgress projectId="p1" sourceId="s1" canEdit budget={budget} />
    </QueryClientProvider>,
  );
  const button = await screen.findByRole('button', { name: '분석 시작' });
  expect(button.parentElement).toHaveTextContent('예산 2 TiB · 약 $10');
});
