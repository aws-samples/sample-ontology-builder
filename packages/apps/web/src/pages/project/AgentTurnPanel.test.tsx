import { render, screen } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import type { AgentTurn } from '../../lib/agentChat';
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
