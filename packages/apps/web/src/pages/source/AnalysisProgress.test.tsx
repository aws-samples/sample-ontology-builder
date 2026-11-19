import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, vi } from 'vitest';
import type { AnalysisRun } from '../../lib/analyses';
import type { Source } from '../../lib/sources';
import { AnalysisProgress } from './AnalysisProgress';
import type { SourceContextStep } from './SourceContextPanel';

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

function show(
  latest: AnalysisRun | null,
  source?: Source,
  progress?: unknown,
  preparation?: SourceContextStep,
) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) =>
      String(url).endsWith('/progress')
        ? progress
          ? Response.json(progress)
          : Response.json({ detail: 'missing' }, { status: 404 })
        : Response.json({ analyses: latest ? [latest] : [] }),
    ),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AnalysisProgress
        projectId="p1"
        sourceId="s1"
        canEdit
        source={source}
        preparation={preparation}
      />
    </QueryClientProvider>,
  );
}

afterEach(() => vi.unstubAllGlobals());

const preparation = (extra: Partial<SourceContextStep> = {}): SourceContextStep => ({
  required: true,
  state: 'active',
  blocksAnalysis: true,
  title: '설명 자료 검토',
  description: '자료를 검토하고 적용하면 분석을 시작합니다.',
  status: '설명 자료 검토 대기',
  actions: <button>검토하기</button>,
  ...extra,
});

test('initial documentation review leads the waiting steps and prevents a separate analysis start', async () => {
  const review = vi.fn();
  show(
    null,
    undefined,
    undefined,
    preparation({ actions: <button onClick={review}>검토하기</button> }),
  );
  const steps = within(await screen.findByRole('list', { name: '분석' })).getAllByRole('listitem');
  expect(steps).toHaveLength(6);
  expect(within(steps[0]).getByText('설명 자료 검토')).toBeInTheDocument();
  expect(steps.map((step) => step.dataset.state)).toEqual([
    'active',
    'waiting',
    'waiting',
    'waiting',
    'waiting',
    'waiting',
  ]);
  expect(screen.getByRole('button', { name: '분석 시작' })).toBeDisabled();
  await userEvent.click(within(steps[0]).getByRole('button', { name: '검토하기' }));
  expect(review).toHaveBeenCalledOnce();
});

test('a confirmed review stays complete and subsequent step numbers include it', async () => {
  show(
    run({}),
    undefined,
    undefined,
    preparation({
      state: 'done',
      blocksAnalysis: false,
      status: '자료 3개 · 검토 완료',
    }),
  );
  expect(await screen.findByText('의미 해석 중 · 4/6단계')).toBeInTheDocument();
  const steps = within(screen.getByRole('list', { name: '분석' })).getAllByRole('listitem');
  expect(steps[0]).toHaveAttribute('data-state', 'done');
  expect(within(steps[0]).getByText('자료 3개 · 검토 완료')).toBeInTheDocument();
  expect(steps[3]).toHaveAttribute('data-state', 'active');
});

test('documentation stays first for file sources, with the recorded import state after it', async () => {
  show(null, csv('ready', ['ready']), undefined, preparation());
  const steps = within(await screen.findByRole('list', { name: '분석' })).getAllByRole('listitem');
  expect(steps).toHaveLength(7);
  expect(within(steps[0]).getByText('설명 자료 검토')).toBeInTheDocument();
  expect(within(steps[0]).getByText('1')).toBeInTheDocument();
  expect(steps[1]).toHaveAttribute('data-state', 'done');
  expect(steps[2]).toHaveAttribute('data-state', 'waiting');
});

test('without attachments the stages stay unchanged and documentation can still be added', async () => {
  show(
    run({}),
    undefined,
    undefined,
    preparation({
      required: false,
      blocksAnalysis: false,
      actions: <button>설명 자료 추가</button>,
    }),
  );
  expect(await screen.findByText('의미 해석 중 · 3/5단계')).toBeInTheDocument();
  expect(screen.queryByText('설명 자료 검토')).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: '설명 자료 추가' })).toBeEnabled();
});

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
  expect(screen.getByRole('list', { name: '목록' })).toBeInTheDocument();
});

test('imported files remain visible once table analysis has started', async () => {
  show(run({ stage: 'profile' }), csv('ready', ['ready', 'ready']));
  await screen.findByText('프로파일 중 · 2/6단계');
  const files = screen.getByRole('region', { name: '파일' });
  expect(within(files).getAllByRole('listitem')).toHaveLength(2);
  expect(within(files).getByText('t0.csv')).toBeInTheDocument();
  expect(screen.getByRole('list', { name: '목록' })).toBeInTheDocument();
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
  const failed = screen.getByRole('listitem', { name: 'db.stores · 실패' });
  expect(failed).toHaveTextContent('실패');
  expect(failed.querySelector('svg')).not.toBeNull();
  expect(failed.tabIndex).toBe(0);
});

test('a table of the list opens where its columns and sample are, a failed one still saying why', async () => {
  const { AnalysisFlow } = await import('./AnalysisFlow');
  const run = {
    status: 'succeeded',
    stage: 'done',
    knowledge_version: 1,
    tables: [{ database: 'db', table: 'stores', status: 'failed', scanned_bytes: 0, error: 'x' }],
    profiled_tables: ['db.orders'],
    interpreted_tables: ['db.orders'],
  } as never;
  const opened = vi.fn();
  render(<AnalysisFlow tables={['db.orders', 'db.stores']} run={run} onOpenTable={opened} />);
  await userEvent.click(screen.getByRole('button', { name: /orders/ }));
  expect(opened).toHaveBeenCalledWith('db.orders');
  // The failed row is reached once, by its button, and named with its state.
  const failed = screen.getByRole('button', { name: 'db.stores · 실패' });
  expect(screen.getByRole('listitem', { name: 'db.stores · 실패' })).not.toHaveAttribute(
    'tabindex',
  );
  failed.focus();
  await userEvent.keyboard('{Enter}');
  expect(opened).toHaveBeenLastCalledWith('db.stores');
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
  const count = async (name: string, total: number) => {
    await userEvent.click(screen.getByRole('button', { name: `${name} ${total}` }));
    const list = screen.getByRole('list', { name });
    expect(within(list).queryAllByRole('listitem')).toHaveLength(total);
    return list;
  };
  await count('목록', 3);
  await count('읽음', 3);
  await count('해석됨', 1);
  await count('지식', 0);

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
  await count('목록', 3);
  await count('읽음', 3);
  await count('해석됨', 2);
  const knowledge = await count('지식', 2);
  expect(within(knowledge).queryByText('users')).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('checkbox', { name: '확인 필요 1' }));
  expect(screen.getAllByRole('listitem', { name: 'dw.users · 실패' })).toHaveLength(1);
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

const step = (phase: string, extra: Record<string, unknown> = {}) => ({
  phase,
  unit: 'queries',
  state: 'running',
  total: null,
  started: 0,
  completed: 0,
  failed: 0,
  revision: 1,
  updated_at: new Date().toISOString(),
  ...extra,
});
const recorded = (status: string, steps: unknown[], extra: Record<string, unknown> = {}) => ({
  run_id: 'r1',
  source_id: 's1',
  status,
  stage: 'publish',
  observed: true,
  steps,
  deadline_at: new Date().toISOString(),
  knowledge_version: null,
  publication: 'none',
  graph: 'none',
  failed_tables: 0,
  partial_tables: 0,
  error: '',
  ...extra,
});

test('the publish stage says the recorded step it is on, out of its twelve, not a half', async () => {
  show(
    run({ stage: 'publish', interpreted_done: 4 }),
    undefined,
    recorded('running', [
      step('assemble', { unit: 'version', state: 'completed', completed: 1 }),
      step('partition_lag', { state: 'completed', completed: 2 }),
      step('verify_metrics', { completed: 5 }),
    ]),
  );
  const publish = (await screen.findByText('지표 검증 · 2/12단계')).closest('li')!;
  expect(publish).toHaveAttribute('data-state', 'active');
  const bar = publish.querySelector('.pipeline-bar span') as HTMLElement;
  expect(bar.style.width).toBe(`${Math.round((2 / 12) * 100)}%`);
});

test('finding relationships has no total: its queries are said and its bar does not claim a share', async () => {
  show(
    run({ stage: 'link', interpreted_done: 0 }),
    undefined,
    recorded('running', [step('link', { completed: 9 })], { stage: 'link' }),
  );
  const link = (await screen.findByText('쿼리 9개 실행')).closest('li')!;
  const bar = link.querySelector('.pipeline-bar') as HTMLElement;
  expect(bar).toHaveAttribute('data-indeterminate', 'true');
  expect((bar.firstChild as HTMLElement).style.width).toBe('');
});

test('an older API without the progress route leaves the run counters and no made-up half', async () => {
  show(run({ stage: 'link', interpreted_done: 0 }));
  await screen.findByText('관계 발견 중 · 2/5단계');
  const link = screen.getByText('관계 발견').closest('li')!;
  expect(link.querySelector('.pipeline-bar')).toHaveAttribute('data-indeterminate', 'true');
});

test('knowledge waiting as a candidate is said to wait, not to be applied', async () => {
  const done = { status: 'succeeded' as const, finished_at: new Date().toISOString() };
  show(
    run({ ...done, stage: 'done', knowledge_version: 3 }),
    undefined,
    recorded('succeeded', [], { knowledge_version: 3, publication: 'candidate', observed: false }),
  );
  expect(await screen.findByText('지식 v3 후보 · 검토 대기')).toBeInTheDocument();
  expect(screen.queryByText('지식 v3 적용')).toBeNull();
});

test('large table inventories render one page and search across the whole source', async () => {
  const { AnalysisFlow } = await import('./AnalysisFlow');
  render(
    <AnalysisFlow
      tables={Array.from({ length: 202 }, (_, i) => `db.table_${String(i).padStart(3, '0')}`)}
      run={undefined}
    />,
  );
  expect(screen.getAllByRole('listitem')).toHaveLength(50);
  await userEvent.click(screen.getByRole('button', { name: '다음 테이블' }));
  expect(screen.getByText('table_050')).toBeVisible();
  await userEvent.type(
    screen.getByRole('searchbox', { name: '테이블 이름으로 찾기' }),
    'table_201',
  );
  expect(screen.getAllByRole('listitem')).toHaveLength(1);
  expect(screen.getByText('table_201')).toBeVisible();
});
