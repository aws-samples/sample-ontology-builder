import { act, render, screen, within } from '@testing-library/react';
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

test('preparing a turn is one real progress step, with no zero tool count or reconnect button', () => {
  render(<AgentTurnPanel turn={turn} connection="live" onResume={vi.fn()} />);
  expect(screen.getByText('질문 읽기')).toBeVisible();
  expect(screen.queryByText(/도구 0회/)).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: '이어서 보기' })).not.toBeInTheDocument();
});

test('the rail keeps earlier work and reports the query step; reconnect only appears after disconnect', () => {
  const progressed: AgentTurn = {
    ...turn,
    calls: [
      { id: 'a', name: 'list_metrics', status: 'completed', elapsed_ms: 12 },
      { id: 'b', name: 'ask', status: 'running', elapsed_ms: 0 },
    ],
    progress: [
      { sequence: 1, phase: 'knowledge', call_id: 'a', stage: '', step: '' },
      { sequence: 2, phase: 'query', call_id: 'b', stage: 'queryspec', step: 'query' },
    ],
  };
  const { rerender } = render(
    <AgentTurnPanel turn={progressed} connection="live" onResume={vi.fn()} />,
  );
  expect(screen.getByText('관련 지표 찾기')).toBeVisible();
  expect(screen.getByText('데이터 조회')).toBeVisible();
  expect(screen.queryByText('질문에 필요한 지식과 도구를 고르고 있습니다')).not.toBeInTheDocument();
  rerender(<AgentTurnPanel turn={progressed} connection="disconnected" onResume={vi.fn()} />);
  expect(screen.getByRole('button', { name: '이어서 보기' })).toBeVisible();
});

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

test('a told turn is one row of chips: checked names, the current step last with its seconds', () => {
  const { container, rerender } = render(
    <AgentTurnPanel
      turn={{
        ...turn,
        progress: [{ sequence: 1, phase: 'query', call_id: '', stage: '', step: '' }],
      }}
      connection="live"
      onResume={vi.fn()}
      live={told(2, '데이터를 조회하고 있습니다', [earlier, reading])}
    />,
  );
  expect(screen.getByRole('status')).toHaveTextContent('데이터 조회');
  // The rail, the generic heading and the server's sentence give way to the chips.
  expect(screen.queryByText('답변을 준비하고 있습니다')).not.toBeInTheDocument();
  expect(screen.queryByText('데이터를 조회하고 있습니다')).not.toBeInTheDocument();
  const chips = container.querySelectorAll('.agent-chips > .agent-step');
  expect(chips).toHaveLength(2);
  expect(chips[0]).toHaveTextContent('질문 이해');
  expect(within(chips[0] as HTMLElement).getByTitle('1.4초')).toBeInTheDocument();
  expect(chips[1]).toHaveAttribute('aria-current', 'step');
  expect(chips[1]).toHaveTextContent('데이터 조회 중…');
  expect(chips[1]).toHaveTextContent('2.3초');
  const metric = {
    ...reading,
    sequence: 3,
    step: 'checking_definition',
    words: { metric: '총 통화 수' },
  };
  rerender(
    <AgentTurnPanel
      turn={turn}
      connection="live"
      onResume={vi.fn()}
      live={told(3, '…', [earlier, { ...reading, finished_at: 'x' }, metric], metric)}
    />,
  );
  const now = container.querySelector('.agent-step[data-current]')!;
  expect(now).toHaveTextContent("지표 확인 중…'총 통화 수'");
  // Only the current step carries its target; a finished one is its short name.
  expect(container.querySelectorAll('.agent-chips > .agent-step')[1]).toHaveTextContent(
    /^데이터 조회$/,
  );
});

test('more than four steps fold the earlier ones into a chip that lists them', () => {
  const steps = [
    earlier,
    done(2, 'checking_definition', { metric: '총 통화 수' }),
    done(3, 'reading_data'),
    done(4, 'reviewing_results'),
    done(5, 'reading_data'),
    { ...reading, sequence: 6, step: 'composing' },
  ];
  const { container } = render(
    <AgentTurnPanel
      turn={turn}
      connection="live"
      onResume={vi.fn()}
      live={told(6, '…', steps, { step: 'composing' })}
    />,
  );
  const chips = container.querySelectorAll('.agent-chips > .agent-step');
  // The fold, three finished steps, the current one.
  expect(chips).toHaveLength(5);
  const fold = screen.getByRole('button', { name: '앞선 2단계' });
  expect(fold).toHaveAttribute('aria-expanded', 'false');
  expect(chips[4]).toHaveTextContent('답변 작성 중…');
  act(() => fold.click());
  const listed = container.querySelector('.agent-chip-folded')!;
  expect(listed).toHaveTextContent('질문 이해');
  expect(listed).toHaveTextContent('지표 확인');
});

test('the chips are gone once the turn finishes, and name themselves in the reader language', async () => {
  const { rerender } = render(
    <AgentTurnPanel
      turn={turn}
      onResume={vi.fn()}
      live={told(2, '데이터를 조회하고 있습니다', [earlier, reading], { finished: true })}
    />,
  );
  expect(screen.queryByRole('status')).not.toBeInTheDocument();
  try {
    await act(() => i18n.changeLanguage('en'));
    const parts = { ...reading, words: { done: 1, total: 2 } };
    rerender(
      <AgentTurnPanel
        turn={turn}
        onResume={vi.fn()}
        live={told(2, '데이터를 조회하고 있습니다 (2개 중 1개 완료)', [earlier, parts], {
          words: { done: 1, total: 2 },
        })}
      />,
    );
    expect(screen.getByRole('status')).toHaveTextContent('Read data 1/2');
    expect(screen.getByText('Understand')).toBeInTheDocument();
  } finally {
    await act(() => i18n.changeLanguage('ko'));
  }
});
