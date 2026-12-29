import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import i18n from '../../i18n';
import type { AgentTurn } from '../../lib/agentChat';
import { sending } from '../../lib/questions';
import type {
  LiveTurn,
  NarrationEvent,
  ProgressEvent,
  ProgressStep,
} from '../../lib/agentProgress';
import { waitUntil } from '../../test-wait';
import { AgentCalculationContext, AgentTurnPanel } from './AgentTurnPanel';
import { ProgressSection } from './ProgressTimeline';

/** The turn's steps as 자세히 보기 shows them, its fold open. */
const timelineRows = (shown: AgentTurn, live?: LiveTurn) => {
  const { container } = render(<ProgressSection turn={shown} live={live} defaultOpen />);
  return [...container.querySelectorAll<HTMLElement>('.progress-timeline > li')];
};

const turn: AgentTurn = {
  id: 'turn',
  conversation_id: 'c',
  status: 'running',
  cancel_requested: false,
  created_at: new Date().toISOString(),
  finished_at: null,
  model_id: 'claude',
  calls: [],
  question_ids: [],
  model_calls: 0,
  input_tokens: 0,
  output_tokens: 0,
  model_usd: 0,
  withheld: '',
};

const told = (
  sequence: number,
  text: string,
  history: ProgressStep[],
  patch: Partial<ProgressEvent> = {},
): LiveTurn => ({
  receivedAt: Date.now(),
  ready: [],
  progress: {
    type: 'progress',
    turn_id: 'turn',
    sequence,
    step: 'reading_data',
    text,
    words: {},
    language: 'ko',
    started_at: '2026-10-24T03:12:05Z',
    finished_at: null,
    elapsed_ms: 2300,
    turn_elapsed_ms: 6800,
    finished: false,
    first_result_ms: null,
    total_ms: null,
    history,
    ...patch,
  },
});
const earlier: ProgressStep = {
  sequence: 1,
  step: 'understanding',
  text: '질문을 이해하고 있습니다',
  words: {},
  started_at: '2026-10-24T03:12:00Z',
  finished_at: '2026-10-24T03:12:01Z',
  elapsed_ms: 1400,
};
const reading: ProgressStep = {
  ...earlier,
  sequence: 2,
  step: 'reading_data',
  text: '데이터를 조회하고 있습니다',
  finished_at: null,
  elapsed_ms: 2300,
};

const done = (sequence: number, step: string, words = {}): ProgressStep => ({
  ...earlier,
  sequence,
  step,
  text: step,
  words,
});

const stageNames = (container: HTMLElement) =>
  [...container.querySelectorAll('.current-stage-name')].map((name) => name.textContent);

test('only the current stage is shown, in place of the ones before it', () => {
  const history = [
    earlier,
    done(2, 'reading_data'),
    done(3, 'reviewing_results'),
    { ...reading, sequence: 4, step: 'retrying_model', text: 'AI 연결을 다시 시도하고 있습니다' },
  ];
  const { container } = render(
    <AgentTurnPanel
      persistent
      turn={turn}
      onResume={vi.fn()}
      live={told(4, '재시도', history, { step: 'retrying_model' })}
    />,
  );
  expect(screen.getByRole('status')).toHaveTextContent('연결 복구를 시도합니다.');
  expect(container.querySelectorAll('.current-stage-item')).toHaveLength(1);
  expect(stageNames(container)).toEqual(['AI 연결 재시도']);
  expect(container.querySelector('.current-stage')).not.toHaveTextContent('질문 이해');
  expect(container.querySelector('.current-stage')).not.toHaveTextContent('데이터 조회');
  expect(screen.queryByText('완료하지 못한 확인이 있습니다')).toBeNull();
});

test('the next stage rolls into the current one after its name rests in the done colour', async () => {
  const view = (step: string, sequence: number) => (
    <AgentTurnPanel
      persistent
      turn={turn}
      onResume={vi.fn()}
      live={told(sequence, step, [{ ...reading, sequence, step }], { sequence, step })}
    />
  );
  const { container, rerender } = render(view('understanding', 1));
  expect(stageNames(container)).toEqual(['질문 이해']);
  expect(screen.getByRole('status')).toHaveTextContent('질문의 지표와 기간을 확인합니다.');
  expect(container.querySelectorAll('.current-stage .thinking-mark')).toHaveLength(1);
  expect(container.querySelector('.current-stage .thinking-mark img')).toHaveAttribute(
    'src',
    '/brand-mark.svg',
  );
  rerender(view('verifying_result', 2));
  // Announced at once; on screen, the finished stage's name first turns the done colour,
  // while the box and its mark stay as they were (the turn is still under way).
  expect(screen.getByRole('status')).toHaveTextContent(
    '조회 결과가 질문의 조건과 맞는지 확인하고 있습니다.',
  );
  expect(stageNames(container)).toEqual(['질문 이해']);
  expect(container.querySelector('.current-stage-name[data-leaving]')).not.toBeNull();
  expect(container.querySelectorAll('.current-stage .thinking-mark')).toHaveLength(1);
  await waitUntil(() => expect(stageNames(container)).toEqual(['결과 검증']));
  expect(container.querySelector('.current-stage-item')).toHaveTextContent(
    '조회 결과가 질문의 조건과 맞는지 확인하고 있습니다.',
  );
});

test('stages that come faster than the swap skip to the latest instead of queueing', async () => {
  const view = (step: string, sequence: number) => (
    <AgentTurnPanel
      persistent
      turn={turn}
      onResume={vi.fn()}
      live={told(sequence, step, [{ ...reading, sequence, step }], { sequence, step })}
    />
  );
  const { container, rerender } = render(view('understanding', 1));
  const seen = new Set<string>();
  const observer = new MutationObserver(() => stageNames(container).forEach((n) => seen.add(n!)));
  observer.observe(container, { subtree: true, childList: true, characterData: true });
  try {
    rerender(view('searching_schema', 2));
    rerender(view('running_query', 3));
    await waitUntil(() => expect(stageNames(container)).toEqual(['데이터 조회']));
    expect(seen).not.toContain('관련 지식 검색');
  } finally {
    observer.disconnect();
  }
});

test('a reopened completed turn settles to one line and keeps its timed steps', async () => {
  const at = (seconds: number) => new Date(Date.UTC(2026, 9, 24, 3, 12, seconds)).toISOString();
  const saved = told(
    3,
    '완료',
    [
      { ...earlier, started_at: at(0), finished_at: at(1) },
      { ...done(2, 'reviewing_results'), started_at: at(2), finished_at: at(4) },
      {
        ...done(3, 'checking_definition', { metric: '총 통화 수' }),
        started_at: at(4),
        finished_at: at(6),
      },
    ],
    { finished: true, finished_at: at(6), total_ms: 6400 },
  ).progress!;
  const reopened = {
    ...turn,
    created_at: at(0),
    status: 'completed' as const,
    finished_at: at(6),
    progress_detail: saved,
  };
  const open = vi.fn();
  const { container } = render(
    <AgentTurnPanel persistent turn={reopened} onResume={vi.fn()} onOpenProgress={open} />,
  );
  // One quiet line that opens the answer's details on how it went; no history popup.
  const line = screen.getByRole('button', { name: /확인 완료 · 3단계 · 6\.4초/ });
  expect(line).toHaveAccessibleName(/진행 흐름 보기/);
  expect(container.querySelector('.current-stage-name')).toBeNull();
  expect(screen.queryByRole('list', { name: '확인한 과정' })).toBeNull();
  expect(screen.queryByRole('button', { name: /진행 기록/ })).toBeNull();
  await userEvent.click(line);
  expect(open).toHaveBeenCalledOnce();
  const rows = timelineRows(reopened);
  expect(rows.map((row) => row.querySelector('.progress-timeline-at')?.textContent)).toEqual([
    '+0 ms',
    '+2,000 ms',
    '+4,000 ms',
  ]);
  expect(rows[0]).toHaveTextContent('질문을 이해했습니다');
  expect(rows[1]).toHaveTextContent('확인한 내용을 살펴봤습니다');
  expect(rows[2]).toHaveTextContent("지표 '총 통화 수'");
  expect(rows.every((row) => row.dataset.state === 'done')).toBe(true);
});

test('a reopened failed turn settles as interrupted and crosses its last step', async () => {
  const saved = told(1, '실패', [done(1, 'checking_answer')], { finished: true }).progress!;
  const failed = { ...turn, status: 'failed' as const, progress_detail: saved };
  const { container } = render(<AgentTurnPanel persistent turn={failed} onResume={vi.fn()} />);
  expect(container.querySelector('.current-stage-item')).toHaveAttribute(
    'data-state',
    'interrupted',
  );
  expect(container.querySelector('.current-stage')).toHaveTextContent(
    '완료하지 못한 확인이 있습니다 · 1단계',
  );
  // Without an answer to open, the line is plain.
  expect(container.querySelector('button.current-stage-settled')).toBeNull();
  const [row] = timelineRows(failed);
  expect(row).toHaveAttribute('data-state', 'failed');
  expect(row).toHaveTextContent('답변 점검 · 끝나지 않음');
});

test('what was said goes under the step it was said in; the stage view leaves it to the prose above', async () => {
  const at = (seconds: number) => new Date(Date.UTC(2026, 9, 24, 3, 12, seconds)).toISOString();
  const line = (sequence: number, source: 'agent' | 'host', text: string, seconds: number) =>
    ({
      type: 'narration',
      turn_id: 'turn',
      sequence,
      source,
      kind: source === 'agent' ? 'preface' : 'rows',
      text,
      words: {},
      language: 'ko',
      at: at(seconds),
      final: true,
    }) satisfies NarrationEvent;
  const live: LiveTurn = {
    ...told(2, '조회', [
      { ...earlier, started_at: at(0), finished_at: at(1) },
      { ...reading, started_at: at(2) },
    ]),
    narration: [
      line(1, 'agent', "'총 통화 수'를 통화 건수 합계로 보겠습니다.", 0.5),
      line(2, 'host', '결과 12행을 받았습니다', 3),
    ],
  };
  const working = { ...turn, created_at: at(0) };
  const { container } = render(
    <AgentTurnPanel persistent turn={working} onResume={vi.fn()} live={live} />,
  );
  const stage = container.querySelector('.current-stage-item')!;
  expect(stage).toHaveTextContent('데이터 조회');
  // At most two one-line lines: the purpose and what a data result reported. The agent's
  // sentence is its prose, drawn just above the stage, not said again in it.
  const lines = [...stage.querySelectorAll('.current-stage-line')];
  expect(lines.map((line) => line.textContent)).toEqual([
    '요청한 계산을 처리하고 있습니다.',
    '결과 12행을 받았습니다',
  ]);
  const rows = timelineRows(working, live);
  expect(rows[0]).toHaveTextContent("'총 통화 수'를 통화 건수 합계로 보겠습니다.");
  expect(rows[0]).not.toHaveTextContent('결과 12행을 받았습니다');
  expect(rows[1]).toHaveTextContent('데이터를 조회하고 있습니다');
  expect(rows[1]).toHaveTextContent('결과 12행을 받았습니다');
  expect(rows[1]).toHaveAttribute('data-state', 'now');
  expect(rows[1].querySelector('.progress-timeline-dot')).not.toBeNull();
  expect(rows[1].querySelector('.progress-timeline-at')).toHaveTextContent('+2,000 ms');
});

test('observed query substeps explain the current work, not an elapsed-time guess', () => {
  const { container, rerender } = render(
    <AgentTurnPanel
      turn={turn}
      onResume={vi.fn()}
      live={told(2, '검색', [done(2, 'searching_schema')], { step: 'searching_schema' })}
    />,
  );
  expect(container).toHaveTextContent('질문과 관련된 지표와 테이블을 찾고 있습니다.');
  expect(container).not.toHaveTextContent('결과 검증');
  rerender(
    <AgentTurnPanel
      turn={turn}
      onResume={vi.fn()}
      live={told(3, '검증', [done(3, 'verifying_result')], { step: 'verifying_result' })}
    />,
  );
  expect(container).toHaveTextContent('조회 결과가 질문의 조건과 맞는지 확인하고 있습니다.');
  expect(container).not.toHaveTextContent('질문과 관련된 지표와 테이블을 찾고 있습니다.');
});

test('current plans replace on retry and clear on a new empty snapshot or revoked access', () => {
  const plan = {
    question_id: 'calculation',
    revision: 4,
    attempt: 1,
    stage: 'queryspec',
    step: 'query',
    measures: ['소유자 수'],
    groups: ['지역'],
    filters: ['완료된 거래'],
    relationships: ['소유 관계'],
    period: '2026-10-01 ~ 2026-10-31',
  };
  const draw = (patch: Partial<AgentTurn>) => (
    <AgentTurnPanel turn={{ ...turn, ...patch }} onResume={vi.fn()} />
  );
  const { container, rerender } = render(draw({ current_plans: [plan] }));
  expect(screen.getByRole('region', { name: '현재 계산 기준' })).toHaveTextContent('소유 관계');
  rerender(draw({ current_plans: [{ ...plan, attempt: 2, revision: 6, measures: ['거래 수'] }] }));
  expect(container).toHaveTextContent('거래 수');
  expect(container).not.toHaveTextContent('소유자 수');
  rerender(draw({ current_plans: [] }));
  expect(screen.queryByRole('region', { name: '현재 계산 기준' })).toBeNull();
  rerender(draw({ current_plans: [plan], withheld: 'access.narrowed' }));
  expect(container).toBeEmptyDOMElement();
});

test('persistent progress keeps its surface through plan changes and completion', async () => {
  const plan = {
    question_id: 'calculation',
    revision: 4,
    attempt: 1,
    stage: 'queryspec',
    step: 'query',
    measures: ['총 매출'],
    groups: ['일자'],
    filters: [],
    relationships: [],
    period: '2026-11-06 ~ 2026-11-12',
  };
  const draw = (patch: Partial<AgentTurn>) => (
    <>
      <AgentTurnPanel persistent turn={{ ...turn, ...patch }} onResume={vi.fn()} />
      <AgentCalculationContext
        turn={{ ...turn, ...patch }}
        active={patch.status !== 'completed'}
        results={[]}
      />
    </>
  );
  const { container, rerender } = render(draw({}));
  const workspace = screen.getByRole('region', { name: '답변 진행' });
  const stage = container.querySelector('.current-stage');
  expect(within(workspace).queryByRole('button')).toBeNull();
  rerender(draw({ current_plans: [plan] }));
  expect(screen.getByRole('region', { name: '답변 진행' })).toBe(workspace);
  expect(screen.getByRole('region', { name: '현재 계산 기준' })).toHaveTextContent('총 매출');
  expect(within(workspace).queryByRole('region', { name: '현재 계산 기준' })).toBeNull();
  rerender(draw({ current_plans: [] }));
  expect(screen.getByRole('region', { name: '현재 계산 기준' })).toHaveTextContent(
    '계산 기준을 확인하고 있습니다.',
  );
  expect(screen.getByRole('region', { name: '현재 계산 기준' })).not.toHaveTextContent('총 매출');
  rerender(draw({ current_plans: [{ ...plan, attempt: 2, revision: 6, measures: ['순 매출'] }] }));
  expect(screen.getByRole('region', { name: '현재 계산 기준' })).toHaveTextContent('순 매출');
  expect(screen.getByRole('region', { name: '현재 계산 기준' })).not.toHaveTextContent('총 매출');
  rerender(draw({ status: 'completed', finished_at: new Date().toISOString(), current_plans: [] }));
  expect(screen.getByRole('region', { name: '답변 진행' })).toBe(workspace);
  expect(container.querySelector('.current-stage')).toBe(stage);
  expect(within(workspace).getByRole('status')).toHaveTextContent('확인 완료 · 1단계');
  await waitUntil(() => {
    expect(workspace.querySelector('.current-stage-settled')).toHaveTextContent('확인 완료');
    expect(workspace.querySelectorAll('.current-stage-item')).toHaveLength(1);
  });
  rerender(draw({ withheld: 'access.narrowed' }));
  expect(screen.queryByRole('region', { name: '답변 진행' })).toBeNull();
});

test('one fixed Knoria indicator updates its actual activity without rebuilding the mark', () => {
  const { container, rerender } = render(
    <AgentTurnPanel turn={turn} onResume={vi.fn()} live={told(2, '조회', [earlier, reading])} />,
  );
  const status = screen.getByRole('status', { name: '생각 중' });
  expect(status).toHaveTextContent('데이터 조회');
  const mark = status.querySelector('img');
  expect(mark).toHaveAttribute('src', '/brand-mark.svg');
  rerender(
    <AgentTurnPanel
      turn={turn}
      onResume={vi.fn()}
      live={told(3, '검토', [earlier, reading, done(3, 'reviewing_results')])}
    />,
  );
  expect(screen.getByRole('status', { name: '생각 중' })).toBe(status);
  expect(status.querySelector('img')).toBe(mark);
  expect(status).toHaveTextContent('결과 검토');
  expect(container.querySelector('.current-stage')).toBeNull();
  expect(container.querySelector('details')).toBeNull();
});

test('data activity omits counts from individual split calls', () => {
  const progress = (completed: number) =>
    told(2, '데이터를 조회하고 있습니다', [
      earlier,
      { ...reading, words: { done: completed, total: 3 } },
    ]);
  const { rerender } = render(<AgentTurnPanel turn={turn} onResume={vi.fn()} live={progress(0)} />);
  expect(screen.getByRole('status')).toHaveTextContent('데이터 조회');
  expect(screen.getByRole('status')).not.toHaveTextContent('0/3');

  rerender(<AgentTurnPanel turn={turn} onResume={vi.fn()} live={progress(1)} />);
  expect(screen.getByRole('status')).toHaveTextContent('데이터 조회');
  expect(screen.getByRole('status')).not.toHaveTextContent('1/3');
});

test('recovery remains available when the connection breaks', () => {
  const resume = vi.fn();
  render(<AgentTurnPanel turn={turn} onResume={resume} connection="disconnected" />);
  act(() => screen.getByRole('button', { name: '이어서 보기' }).click());
  expect(resume).toHaveBeenCalledOnce();
});

test('completed work settles to one line; its steps are read in the answer, not a popup', () => {
  const history = [
    earlier,
    done(2, 'checking_definition'),
    done(3, 'reading_data'),
    done(4, 'reviewing_results'),
    { ...done(5, 'composing'), started_at: '2026-10-24T03:12:01.400Z' },
  ];
  const ended = {
    ...turn,
    status: 'completed' as const,
    created_at: earlier.started_at,
    finished_at: new Date().toISOString(),
  };
  const live = told(5, '완료', history, { finished: true });
  const { container } = render(<AgentTurnPanel turn={ended} onResume={vi.fn()} live={live} />);
  expect(container.querySelector('.current-stage-settled')).toHaveTextContent('확인 완료 · 5단계');
  expect(screen.queryByRole('button', { name: /진행 기록/ })).toBeNull();
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(screen.queryByRole('list')).toBeNull();
  const rows = timelineRows(ended, live);
  expect(rows).toHaveLength(5);
  expect(rows.at(-1)).toHaveTextContent('+1,400 ms답변을 작성했습니다');
});

test('thinking label follows the selected language and withheld work stays hidden', async () => {
  const { container, rerender } = render(<AgentTurnPanel turn={turn} onResume={vi.fn()} />);
  try {
    await act(() => i18n.changeLanguage('en'));
    expect(screen.getByRole('status', { name: 'Thinking' })).toBeInTheDocument();
    rerender(<AgentTurnPanel turn={{ ...turn, withheld: 'access.narrowed' }} onResume={vi.fn()} />);
    expect(container).toBeEmptyDOMElement();
  } finally {
    await act(() => i18n.changeLanguage('ko'));
  }
});

test('shows only the current real target beside the status and keeps elapsed time out of announcements', () => {
  const { container } = render(
    <AgentTurnPanel
      turn={{ ...turn, created_at: new Date(Date.now() - 12000).toISOString() }}
      onResume={vi.fn()}
      live={told(2, '지표 확인', [], {
        step: 'checking_definition',
        words: { metric: '총 통화 수' },
      })}
    />,
  );
  expect(screen.getByRole('status')).toHaveTextContent('지표 확인');
  expect(screen.getByRole('status')).toHaveTextContent('총 통화 수');
  expect(container.querySelector('.thinking-elapsed')).toHaveAttribute('aria-hidden', 'true');
  expect(container.querySelector('.thinking-elapsed')).toHaveTextContent(/12초/);
});

test('a turn that never started reads as failed history, its time stopped where it ended', () => {
  // Asked long ago, never started by the runtime: the server ended it past its claim
  // window (job.start_failed), so its seconds stop at that end and no longer tick.
  vi.useFakeTimers();
  try {
    const asked = Date.now() - 69_574_000;
    const unstarted: AgentTurn = {
      ...turn,
      status: 'failed',
      created_at: new Date(asked).toISOString(),
      finished_at: new Date(asked + 91_000).toISOString(),
    };
    const { container } = render(<AgentTurnPanel turn={unstarted} onResume={vi.fn()} />);
    expect(screen.getByRole('status')).toHaveTextContent('완료하지 못한 확인이 있습니다');
    expect(container.querySelector('[data-active]')).toBeNull();
    expect(container.querySelector('.thinking-elapsed')).toBeNull();
    expect(screen.queryByRole('button', { name: '이어서 보기' })).toBeNull();
    expect(container).toHaveTextContent('1분 31초');
    act(() => vi.advanceTimersByTime(5000));
    expect(container).toHaveTextContent('1분 31초');
    expect(container).not.toHaveTextContent('1159분');
  } finally {
    vi.useRealTimers();
  }
});

test('a reopened turn places its stored lines under their steps by when they were said', () => {
  const at = (seconds: number) => new Date(Date.UTC(2026, 9, 24, 3, 12, seconds)).toISOString();
  const saved = told(
    2,
    '완료',
    [
      { ...earlier, started_at: at(0), finished_at: at(1) },
      { ...done(2, 'reading_data'), started_at: at(2), finished_at: at(5) },
    ],
    { finished: true, finished_at: at(5), total_ms: 5000 },
  ).progress!;
  const rows = timelineRows({
    ...turn,
    created_at: at(0),
    status: 'completed',
    finished_at: at(5),
    progress_detail: saved,
    narration: [
      { sequence: 1, source: 'agent', kind: 'preface', text: '합계로 보겠습니다.', at: at(0) },
      { sequence: 2, source: 'host', kind: 'rows', text: '결과 3행을 받았습니다', at: at(4) },
      // Stored before turns kept the time: no step to sit under.
      { sequence: 3, source: 'host', kind: 'rows', text: '시간 없는 줄' },
    ],
  });
  expect(rows[0]).toHaveTextContent('합계로 보겠습니다.');
  expect(rows[1]).toHaveTextContent('결과 3행을 받았습니다');
  expect(rows.map((row) => row.textContent).join(' ')).not.toContain('시간 없는 줄');
});

function writingProgress(language = 'ko') {
  const writing = {
    ...reading,
    sequence: 3,
    step: 'interpreting_question',
    text: 'private text',
    words: { activity: 'direct_write', reads: 2 },
  };
  return told(
    3,
    'private text',
    [
      done(1, 'interpreting_question', { activity: 'ontop_write' }),
      done(2, 'interpreting_question', { activity: 'ontop_translate' }),
      writing,
    ],
    { ...writing, language },
  );
}

test('the stage uses the answer language, two server clocks and only host counters', async () => {
  const live = writingProgress();
  const before = Date.now();
  live.receivedAt = before - 5000;
  try {
    await act(() => i18n.changeLanguage('en'));
    const { container } = render(
      <AgentTurnPanel persistent turn={turn} live={live} connection="live" onResume={vi.fn()} />,
    );
    const stage = container.querySelector('.current-stage-item')!;
    expect(stage).toHaveTextContent('SQL 작성');
    expect(stage).toHaveTextContent('중간 조회 2건 완료');
    expect(stage).toHaveTextContent(/현재 [78]초 · 전체 1[12]초/);
    expect(stage).not.toHaveTextContent('private text');
    expect(screen.getByRole('status')).not.toHaveTextContent('초');
    expect(i18n.resolvedLanguage).toBe('en');
    const rows = timelineRows(turn, live);
    expect(rows[0]).toHaveTextContent('Building query');
    expect(rows[1]).toHaveTextContent('Translating query');
    expect(rows[2]).toHaveAttribute('data-state', 'now');
  } finally {
    await act(() => i18n.changeLanguage('ko'));
  }
});

test('a quiet stream waits for a signal without inferring a failed query or a new step', () => {
  const live = writingProgress();
  live.receivedAt = Date.now() - 40_000;
  const view = (input: LiveTurn) => (
    <AgentTurnPanel persistent turn={turn} live={input} connection="live" onResume={vi.fn()} />
  );
  const { container, rerender } = render(view(live));
  expect(screen.getByRole('status')).toHaveTextContent('서버에서 새 신호를 기다리고 있습니다.');
  expect(container.querySelector('[data-response-sequence]')).toHaveAttribute(
    'data-response-sequence',
    '3',
  );
  rerender(view({ ...live, signalAt: Date.now() }));
  expect(screen.getByRole('status')).not.toHaveTextContent('새 신호');
  expect(screen.getByRole('status')).toHaveTextContent('중간 조회 2건 완료');
  expect(container.querySelector('[data-response-sequence]')).toHaveAttribute(
    'data-response-sequence',
    '3',
  );
});

test('path progress is hidden when the caller loses access', () => {
  const { container } = render(
    <AgentTurnPanel
      persistent
      turn={{ ...turn, withheld: 'access.narrowed' }}
      live={writingProgress()}
      onResume={vi.fn()}
    />,
  );
  expect(container).toBeEmptyDOMElement();
});

test('a remaining question shows its own review without inheriting a settled parent clock or stale signal', () => {
  const now = Date.now();
  const parent = {
    ...turn,
    created_at: new Date(now - 75000).toISOString(),
    status: 'completed' as const,
    finished_at: new Date(now - 72000).toISOString(),
  };
  const stale = { ...writingProgress(), receivedAt: now - 70000 };
  const work = {
    ...sending('Summary', 'c'),
    stage: 'direct' as const,
    step: 'review' as const,
    response_language: 'ko' as const,
  };
  const { container } = render(
    <AgentTurnPanel
      persistent
      forceActive
      turn={parent}
      workQuestion={work}
      live={stale}
      connection="live"
      onResume={vi.fn()}
    />,
  );
  expect(screen.getByRole('status')).toHaveTextContent('조회 결과 확인');
  expect(container.querySelector('.current-stage-elapsed')).toHaveTextContent(/1분 1[5-9]초/);
  expect(container).not.toHaveTextContent('새 신호');
  expect(container).not.toHaveTextContent('SQL 작성');
});
