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

test('a told step is one sentence in place of the rail, replaced as the turn moves on', () => {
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
  const line = screen.getByRole('status');
  expect(line).toHaveAttribute('aria-live', 'polite');
  expect(line).toHaveTextContent('데이터를 조회하고 있습니다');
  expect(screen.getByText('7초')).toBeVisible();
  // The rail and the generic heading are folded into the one line.
  expect(screen.queryByText('답변을 준비하고 있습니다')).not.toBeInTheDocument();
  expect(container.querySelectorAll('.question-progress-line')).toHaveLength(1);
  const steps = container.querySelector('details.agent-live-steps')!;
  expect(steps).not.toHaveAttribute('open');
  expect(within(steps as HTMLElement).getByText('과정 보기')).toBeInTheDocument();
  expect(within(steps as HTMLElement).getByText('1.4초')).toBeInTheDocument();
  const composing = {
    ...reading,
    sequence: 3,
    step: 'composing',
    text: '답변을 작성하고 있습니다',
  };
  rerender(
    <AgentTurnPanel
      turn={turn}
      connection="live"
      onResume={vi.fn()}
      live={told(
        3,
        '답변을 작성하고 있습니다',
        [earlier, { ...reading, finished_at: 'x' }, composing],
        {
          step: 'composing',
        },
      )}
    />,
  );
  expect(screen.getByRole('status')).toHaveTextContent('답변을 작성하고 있습니다');
  expect(
    screen.queryByText('데이터를 조회하고 있습니다', { selector: '.agent-live-step-text' }),
  ).toBeNull();
  expect(container.querySelectorAll('.agent-live-steps .question-progress-step')).toHaveLength(3);
});

test('the told line is gone once the turn finishes, and says itself in the reader language', async () => {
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
    rerender(
      <AgentTurnPanel
        turn={turn}
        onResume={vi.fn()}
        live={told(2, '데이터를 조회하고 있습니다 (2개 중 1개 완료)', [earlier, reading], {
          words: { done: 1, total: 2 },
        })}
      />,
    );
    expect(screen.getByRole('status')).toHaveTextContent('Reading data (1 of 2 parts done)');
    expect(screen.getByText('Show steps')).toBeInTheDocument();
  } finally {
    await act(() => i18n.changeLanguage('ko'));
  }
});
