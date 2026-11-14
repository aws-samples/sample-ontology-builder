import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, expect, test, vi } from 'vitest';
import * as agentChat from '../../lib/agentChat';
import type { AgentTurn } from '../../lib/agentChat';
import { keys } from '../../lib/query-keys';
import { questionsApi, sending, type Question } from '../../lib/questions';
import { useQuestionLifecycle } from './useQuestionLifecycle';

const noop = () => {};
const parent: Question = {
  ...sending('Count the demo purchases by region', 'c'),
  id: 'parent',
  status: 'chat',
};
const pending: Question = {
  ...sending('Count the West purchases', 'c'),
  id: 'pending',
  agent_turn_id: parent.id,
  stage: 'queryspec',
  step: 'query',
};
const choice: Question = {
  ...sending('Choose the demo purchase scope', 'c'),
  id: 'choice',
  status: 'needs_clarification',
  agent_turn_id: parent.id,
};
const done: Question = {
  ...sending('Count the East purchases', 'c'),
  id: 'done',
  status: 'answered',
  agent_turn_id: parent.id,
};
const completed: AgentTurn = {
  id: parent.id,
  conversation_id: 'c',
  status: 'completed',
  cancel_requested: false,
  created_at: parent.asked_at,
  finished_at: parent.asked_at,
  model_id: 'test',
  calls: [],
  question_ids: [pending.id, choice.id, done.id],
  model_calls: 1,
  input_tokens: 0,
  output_tokens: 0,
  model_usd: 0,
  revision: 1,
  withheld: '',
};
function setup(initial: Question[] = [parent, done, choice, pending]) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  });
  client.setQueryData(keys.conversations('p'), { conversations: [] });
  client.setQueryData(keys.conversation('p', 'c'), { questions: initial });
  client.setQueryData(keys.agentTurns('p', 'c'), { turns: [completed] });
  vi.spyOn(questionsApi, 'conversations').mockResolvedValue({ conversations: [] });
  vi.spyOn(questionsApi, 'inConversation').mockResolvedValue({
    questions: initial,
  });
  vi.spyOn(agentChat.agentTurns, 'list').mockResolvedValue({ turns: [completed] });
  const fetch = vi.fn(() => Promise.reject(new Error('Unexpected network request')));
  vi.stubGlobal('fetch', fetch);
  const view = renderHook(
    () =>
      useQuestionLifecycle({
        projectId: 'p',
        enabled: true,
        current: 'c',
        setCurrent: noop,
        model: 'test',
        setText: noop,
        useAgent: true,
      }),
    {
      wrapper: ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      ),
    },
  );
  return { ...view, client, fetch };
}
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

test('a completed turn reconciles missing results without another realtime notification', async () => {
  const readChild = vi.spyOn(questionsApi, 'question');
  const { result, client } = setup([parent]);
  const list = vi.mocked(questionsApi.inConversation);
  await waitFor(() => expect(list).toHaveBeenCalled(), { timeout: 4000 });
  expect(result.current.thread.map((q) => q.id)).toEqual([parent.id]);
  list.mockResolvedValue({
    questions: [parent, done, choice, { ...pending, status: 'not_answerable' }],
  });
  await waitFor(() => expect(result.current.thread).toHaveLength(4), { timeout: 4000 });
  expect(result.current.thread.find((q) => q.id === pending.id)?.status).toBe('not_answerable');
  expect(readChild).not.toHaveBeenCalled();
  client.clear();
});

test('a completed parent does not stop polling its running sibling or restart orchestration', async () => {
  const read = vi
    .spyOn(questionsApi, 'question')
    .mockResolvedValueOnce(pending)
    .mockResolvedValue({ ...pending, status: 'answered' });
  const { result, client, fetch } = setup();
  await waitFor(() =>
    expect(result.current.thread.find((q) => q.id === pending.id)?.status).toBe('answered'),
  );
  expect(read.mock.calls.length).toBeGreaterThanOrEqual(2);
  expect(read.mock.calls.every(([, id]) => id === pending.id)).toBe(true);
  expect(result.current.thread.find((q) => q.id === choice.id)?.status).toBe('needs_clarification');
  expect(result.current.thread.find((q) => q.id === done.id)?.status).toBe('answered');
  expect(fetch).not.toHaveBeenCalled();
  client.clear();
});

test('stopping a surviving child targets that child rather than its completed parent', async () => {
  vi.spyOn(questionsApi, 'question').mockResolvedValue(pending);
  const stopChild = vi
    .spyOn(questionsApi, 'cancel')
    .mockResolvedValue({ ...pending, status: 'cancelled', cancel_requested: true });
  const stopParent = vi.spyOn(agentChat.agentTurns, 'cancel');
  const { result, client } = setup();
  await act(() => result.current.stop.mutateAsync(pending.id));
  expect(stopChild).toHaveBeenCalledExactlyOnceWith('p', pending.id);
  expect(stopParent).not.toHaveBeenCalled();
  await waitFor(() =>
    expect(result.current.thread.find((q) => q.id === pending.id)?.status).toBe('cancelled'),
  );
  expect(result.current.thread.find((q) => q.id === choice.id)?.status).toBe('needs_clarification');
  client.clear();
});

test('replying to one child keeps the original request and leaves sibling jobs alone', async () => {
  vi.spyOn(questionsApi, 'question').mockResolvedValue(pending);
  const continued = { ...parent, id: 'reply-parent' };
  const ask = vi.spyOn(agentChat, 'askAgent').mockResolvedValue(continued);
  const stopChild = vi.spyOn(questionsApi, 'cancel');
  const { result, client, fetch } = setup();
  await act(() =>
    result.current.reply.mutateAsync({ id: choice.id, answer: { option: 0, remember: false } }),
  );
  expect(ask).toHaveBeenCalledOnce();
  expect(ask.mock.calls[0][0]).toMatchObject({
    question: parent.question,
    replyTo: choice.id,
    reply: { option: 0, remember: false },
  });
  expect(result.current.thread.find((q) => q.id === pending.id)?.status).toBe('running');
  expect(result.current.thread.find((q) => q.id === done.id)?.status).toBe('answered');
  expect(stopChild).not.toHaveBeenCalled();
  expect(fetch).not.toHaveBeenCalled();
  client.clear();
});

test('a grouped reply keeps one parent request and one mutation for all reviewed children', async () => {
  vi.spyOn(questionsApi, 'question').mockResolvedValue(pending);
  const ask = vi.spyOn(agentChat, 'askAgent').mockResolvedValue({ ...parent, id: 'batch-reply' });
  const batch = [choice.id, 'other-choice'].map((id) => ({
    question_id: id,
    knowledge_version: 12,
    clarification: {
      kind: 'choice' as const,
      term: 'region',
      question: 'Which region?',
      options: [],
    },
    scope_selection: null,
    reply: { text: 'North', remember: false },
  }));
  const { result, client, fetch } = setup();
  await act(() =>
    result.current.reply.mutateAsync({ id: choice.id, answer: batch[0].reply, batch }),
  );
  expect(ask).toHaveBeenCalledOnce();
  expect(ask.mock.calls[0][0]).toMatchObject({
    question: parent.question,
    replyTo: choice.id,
    reply: batch[0].reply,
    replyBatch: batch,
  });
  expect(result.current.thread.find((q) => q.id === pending.id)?.status).toBe('running');
  expect(fetch).not.toHaveBeenCalled();
  client.clear();
});
