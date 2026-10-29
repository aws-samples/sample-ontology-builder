import { act, cleanup, render, waitFor } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import type { AgentTurn } from '../../lib/agentChat';
import type { Question } from '../../lib/questions';
import { AgentResponse } from './AgentResponse';

const question: Question = {
  id: 'q1',
  conversation_id: 'c1',
  question: '지난달 매출',
  status: 'running',
  asked_at: '2026-10-28T00:00:00Z',
  finished_at: null,
  answer: null,
  error: '',
  term_answer: null,
  knowledge_added: null,
  response_language: 'ko',
};
const turn: AgentTurn = {
  id: 'q1',
  conversation_id: 'c1',
  status: 'running',
  cancel_requested: false,
  created_at: question.asked_at,
  finished_at: null,
  model_id: 'claude',
  calls: [],
  question_ids: [],
  model_calls: 1,
  input_tokens: 0,
  output_tokens: 0,
  model_usd: 0,
  withheld: '',
  narration: [],
  progress: [],
};
const text = '지난달 매출을 전월과 비교하겠습니다.';
const preface = { sequence: 1, source: 'agent' as const, kind: 'preface', text };
const renderTurn = (next: Partial<AgentTurn>, q = question) => (
  <AgentResponse question={q} turn={{ ...turn, ...next }} />
);
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

test('no event or elapsed time fabricates model text', () => {
  vi.useFakeTimers();
  const { container } = render(renderTurn({}));
  act(() => vi.advanceTimersByTime(60_000));
  expect(container.textContent).toBe('');
});

test('draft, preface, next draft and final answer share the same surface and keep earlier text', async () => {
  const { container, rerender } = render(renderTurn({ draft: text }));
  await waitFor(() => expect(container).toHaveTextContent(text));
  // Text is visible even before the lazy renderer arrives. Track stable word nodes once it does.
  await waitFor(() => expect(container.querySelector('.model-word')).not.toBeNull());
  const surface = container.querySelector('.agent-prose');
  const paragraph = container.querySelector('p');
  const first = container.querySelector('.model-word');
  rerender(renderTurn({ draft: '' }));
  expect(container).toHaveTextContent(text);
  rerender(renderTurn({ narration: [preface], draft: '' }));
  expect(container.querySelector('p')).toBe(paragraph);
  expect(container.querySelector('.model-word')).toBe(first);
  rerender(
    renderTurn({ narration: [preface], model_calls: 2, draft: '확인한 매출은 12원입니다.' }),
  );
  await waitFor(() => expect(container).toHaveTextContent('확인한 매출은 12원입니다.'));
  expect(container).toHaveTextContent(text);
  expect(container.querySelector('.model-word')).toBe(first);
  rerender(renderTurn({ narration: [preface], model_calls: 2, status: 'completed', draft: '' }));
  expect(container).toHaveTextContent('12원입니다.');
  const final: Question = {
    ...question,
    status: 'chat',
    answer: {
      question: question.question,
      status: 'chat',
      message: '확인한 매출은 12원입니다.',
      spec: null,
      sql: '',
      columns: [],
      rows: [],
      notes: [],
      clarification: null,
      knowledge_version: 1,
      elapsed_ms: {},
      scanned_bytes: 0,
    },
  };
  rerender(
    renderTurn({ narration: [preface], model_calls: 2, status: 'completed', draft: '' }, final),
  );
  expect(container.querySelector('.agent-prose')).toBe(surface);
  expect(container.querySelector('p')).toBe(paragraph);
  expect(container.querySelector('.model-word')).toBe(first);
  expect(container.querySelectorAll('p')).toHaveLength(2);
  expect(container.querySelector('.agent-response')).toBeNull();
});

test('keeps all accepted prefaces without duplicates, but never presents host templates as model prose', async () => {
  const narration = [
    preface,
    preface,
    { ...preface, sequence: 2, text: '비교 기준을 확인하겠습니다.' },
    { ...preface, sequence: 3, text: '추가 조회가 필요합니다.' },
    { ...preface, sequence: 4, source: 'host' as const, text: '고정 문구' },
  ];
  const { container } = render(renderTurn({ narration }));
  await waitFor(() => expect(container.querySelectorAll('p')).toHaveLength(3));
  expect(container).toHaveTextContent(text);
  expect(container.textContent).not.toContain('고정 문구');
});

test('revocation and cancellation clear prose immediately, including a held draft', async () => {
  const { container, rerender } = render(renderTurn({ draft: '제한된 값' }));
  await waitFor(() => expect(container).toHaveTextContent('제한된 값'));
  rerender(renderTurn({ withheld: 'access.narrowed' }));
  expect(container.textContent).toBe('');
  rerender(renderTurn({ draft: '', withheld: '' }));
  expect(container.textContent).toBe('');
  rerender(renderTurn({ draft: '새로 확인한 값' }));
  await waitFor(() => expect(container).toHaveTextContent('새로 확인한 값'));
  rerender(renderTurn({ cancel_requested: true }));
  expect(container.textContent).toBe('');
});

test.each(['before-clear', 'after-clear'])(
  'a complete preface consumes its last partial fragment (%s), but not a later response',
  async (order) => {
    const partial = '지난달 매출을';
    const { container, rerender } = render(renderTurn({ draft: partial }));
    await waitFor(() => expect(container).toHaveTextContent(partial));
    const first = container.querySelector('.model-word');
    if (order === 'after-clear') rerender(renderTurn({ draft: '' }));
    rerender(renderTurn({ narration: [preface], draft: order === 'before-clear' ? partial : '' }));
    expect(container.querySelectorAll('p')).toHaveLength(1);
    expect(container.textContent).toBe(text);
    expect(container.querySelector('.model-word')).toBe(first);
    rerender(renderTurn({ narration: [preface], draft: '' }));
    expect(container.textContent).toBe(text);
    rerender(renderTurn({ narration: [preface], model_calls: 2, draft: partial }));
    expect(container.querySelectorAll('p')).toHaveLength(2);
    expect(container.querySelectorAll('p')[1]).toHaveTextContent(partial);
  },
);
