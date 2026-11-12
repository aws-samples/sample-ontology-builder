import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import i18n from '../../i18n';
import type { AgentTurn } from '../../lib/agentChat';
import type { LiveTurn, ProgressEvent, ProgressStep } from '../../lib/agentProgress';
import { AgentTurnPanel } from './AgentTurnPanel';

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
  expect(container.querySelector('.progress-chips')).toBeNull();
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

test('completed work opens all its steps in a popup from its own history button', async () => {
  const history = [
    earlier,
    done(2, 'checking_definition'),
    done(3, 'reading_data'),
    done(4, 'reviewing_results'),
    done(5, 'composing'),
  ];
  const ended = { ...turn, status: 'completed' as const, finished_at: new Date().toISOString() };
  const { container } = render(
    <AgentTurnPanel
      turn={ended}
      onResume={vi.fn()}
      live={told(5, '완료', history, { finished: true })}
    />,
  );
  expect(screen.queryByRole('status')).toBeNull();
  const trigger = screen.getByRole('button', { name: /진행 기록/ });
  expect(trigger).toHaveAttribute('aria-expanded', 'false');
  expect(container.querySelector('details')).toBeNull();
  expect(screen.queryByRole('list')).toBeNull();
  await userEvent.click(trigger);
  const dialog = screen.getByRole('dialog', { name: '진행 기록' });
  expect(within(dialog).getAllByRole('listitem')).toHaveLength(5);
  expect(dialog).toHaveTextContent('1.4초');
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
    expect(screen.queryByRole('status')).toBeNull();
    expect(container.querySelector('[data-active]')).toBeNull();
    expect(container.querySelector('.thinking-elapsed')).toBeNull();
    expect(screen.queryByRole('button', { name: '이어서 보기' })).toBeNull();
    expect(container).toHaveTextContent('91초');
    act(() => vi.advanceTimersByTime(5000));
    expect(container).toHaveTextContent('91초');
    expect(container).not.toHaveTextContent('69574초');
  } finally {
    vi.useRealTimers();
  }
});
