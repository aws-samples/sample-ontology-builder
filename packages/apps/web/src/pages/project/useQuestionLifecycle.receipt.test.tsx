import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, expect, test, vi } from 'vitest';
import * as agentChat from '../../lib/agentChat';
import type { AgentTurn } from '../../lib/agentChat';
import { keys } from '../../lib/query-keys';
import { questionsApi, sending, type Question } from '../../lib/questions';
import { conversationProgress } from './conversation-progress';
import { useQuestionLifecycle } from './useQuestionLifecycle';

const noop = () => {};
const parent: Question = {
  ...sending('Find the ledger and service records', 'c'),
  id: 'parent',
  status: 'chat',
  asked_at: '2026-11-01T00:00:00Z',
};
const choice: Question = {
  ...sending('Choose the service region', 'c'),
  id: 'choice',
  status: 'needs_clarification',
  agent_turn_id: parent.id,
  asked_at: '2026-11-01T00:01:00Z',
};
const done: Question = {
  ...sending('Find the ledger record', 'c'),
  id: 'done',
  status: 'answered',
  agent_turn_id: parent.id,
  asked_at: '2026-11-01T00:01:00Z',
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
  question_ids: [choice.id, done.id],
  model_calls: 1,
  input_tokens: 0,
  output_tokens: 0,
  model_usd: 0,
  revision: 1,
  withheld: '',
};
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

test.each(['pending', 'stale'] as const)(
  'an accepted reply retains its request family while conversation refetch is %s',
  async (response) => {
    const accepted: Question = {
      ...parent,
      id: 'accepted-reply',
      status: 'running',
      asked_at: '2026-11-01T00:02:00Z',
      term_answer: { question_id: choice.id, option: 0, text: null },
    };
    const queued: AgentTurn = {
      ...completed,
      id: accepted.id,
      created_at: accepted.asked_at,
      finished_at: null,
      status: 'queued',
      question_ids: [],
    };
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false, staleTime: Infinity } },
    });
    client.setQueryData(keys.conversations('p'), { conversations: [] });
    client.setQueryData(keys.conversation('p', 'c'), {
      questions: [parent, choice, done],
    });
    client.setQueryData(keys.agentTurns('p', 'c'), { turns: [completed] });
    vi.spyOn(questionsApi, 'conversations').mockResolvedValue({
      conversations: [],
    });
    let released = false;
    const release: ((value: { questions: Question[] }) => void)[] = [];
    const refetch = vi.spyOn(questionsApi, 'inConversation').mockImplementation(() =>
      released
        ? Promise.resolve({ questions: [parent, choice, done] })
        : new Promise((resolve) => {
            release.push(resolve);
          }),
    );
    vi.spyOn(agentChat.agentTurns, 'list').mockResolvedValue({
      turns: [completed],
    });
    vi.spyOn(questionsApi, 'question').mockResolvedValue(accepted);
    let stream!: ReadableStreamDefaultController<Uint8Array>;
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => {
        if (url.endsWith('/chat/turns')) return Response.json({ turn: queued, question: accepted });
        if (url.startsWith('/answerer/'))
          return new Response(
            new ReadableStream<Uint8Array>({
              start: (controller) => {
                stream = controller;
              },
            }),
            { headers: { 'content-type': 'text/event-stream' } },
          );
        throw new Error(`Unexpected request ${url}`);
      }),
    );
    const { result, unmount } = renderHook(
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
    await act(() =>
      result.current.reply.mutateAsync({
        id: choice.id,
        answer: { option: 0, remember: false },
      }),
    );
    await waitFor(() => expect(refetch).toHaveBeenCalled());
    const arrived = { ...done, id: 'arrived-result', agent_turn_id: accepted.id };
    if (response === 'stale') {
      await act(async () => {
        client.setQueryData<{ questions: Question[] }>(keys.conversation('p', 'c'), (held) => ({
          questions: [...(held?.questions ?? []), arrived],
        }));
        released = true;
        for (const resolve of release) resolve({ questions: [parent, choice, done] });
      });
      await waitFor(() =>
        expect(client.getQueryState(keys.conversation('p', 'c'))?.fetchStatus).toBe('idle'),
      );
    }
    const thread = result.current.thread;
    const progress = conversationProgress(thread, result.current.turns);
    // Finish the synthetic stream before asserting so even a failing regression test cleans up.
    await act(async () => {
      stream.enqueue(new TextEncoder().encode('data: {"type":"done"}\n\n'));
      stream.close();
    });
    await waitFor(() => expect(result.current.connections[accepted.id]).toBe('closed'));
    unmount();
    client.clear();
    expect.soft(thread).toContainEqual(accepted);
    expect(new Set(progress?.requestIds)).toEqual(
      new Set([
        parent.id,
        choice.id,
        done.id,
        accepted.id,
        ...(response === 'stale' ? [arrived.id] : []),
      ]),
    );
    expect(progress?.preparing).toBe(true);
  },
);
