import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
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
  expect(await screen.findByText('의미 해석 중 · 3/4단계')).toBeInTheDocument();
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
  expect(screen.queryByText(/예산보다/)).toBeNull();
});

test('past its budget, an analysis says so and goes on', async () => {
  show(run({ scanned_bytes: 12e9 }));
  expect(
    await screen.findByText(/예산보다 .* 더 읽음 · 분석은 끝까지 진행합니다/),
  ).toBeInTheDocument();
});

test("a CSV source's import is the first step, its files the tiles", async () => {
  show(run({ status: 'succeeded' }), csv('importing', ['ready', 'importing', 'failed']));
  expect(await screen.findByText('가져오기 중 · 1/5단계')).toBeInTheDocument();
  expect(screen.getByText('1/3개 파일 · 실패 1개')).toBeInTheDocument();
  const tiles = within(screen.getByRole('region', { name: '파일' })).getAllByRole('listitem');
  expect(tiles.map((li) => li.dataset.state)).toEqual(['done', 'active', 'failed']);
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
