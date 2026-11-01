import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, expect, test, vi } from 'vitest';
import * as chat from '../../lib/agentChat';
import type { Following } from '../../lib/answerStream';
import { keys } from '../../lib/query-keys';
import { questionsApi, sending, type Question } from '../../lib/questions';
import { useQuestionLifecycle } from './useQuestionLifecycle';
import { conversationEpoch } from '../../lib/conversation-read';
const conversationEpochForTest = (client: QueryClient) => conversationEpoch(client, 'p', 'c');

const noop = () => {};
const wide: Question = {
  ...sending('Saved question', 'c'),
  id: 'row',
  status: 'answered',
  answer: {
    question: 'Saved question',
    status: 'answered',
    spec: null,
    sql: 'SELECT allowed_value FROM records',
    columns: ['value'],
    rows: [['READABLE']],
    message: 'PRIVATE-PROSE',
    notes: [],
    clarification: null,
    knowledge_version: 1,
    elapsed_ms: {},
    scanned_bytes: 0,
  },
};
const partial: Question = {
  ...wide,
  projection_scope: 'scope-a',
  answer: { ...wide.answer!, message: '' },
};
const sibling: Question = {
  ...wide,
  id: 'sibling',
  question: 'Readable sibling',
  answer: { ...wide.answer!, message: 'Readable sibling prose' },
};
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});
function setup(initial = [wide, sibling], agent = true) {
  const client = new QueryClient({
    defaultOptions: { queries: { staleTime: Infinity, retry: false } },
  });
  client.setQueryData(keys.conversation('p', 'c'), { questions: initial });
  client.setQueryData(keys.conversations('p'), { conversations: [] });
  client.setQueryData(keys.agentTurns('p', 'c'), { turns: [] });
  vi.spyOn(chat.agentTurns, 'list').mockResolvedValue({ turns: [] });
  const view = renderHook(
    () =>
      useQuestionLifecycle({
        projectId: 'p',
        enabled: true,
        current: 'c',
        setCurrent: noop,
        model: 'synthetic',
        setText: noop,
        useAgent: agent,
      }),
    {
      wrapper: ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      ),
    },
  );
  return { ...view, client };
}

test('partial redaction keeps allowed rows and siblings but rejects old streams and receipts', async () => {
  let follow!: Following, finish!: (question: Question) => void;
  vi.spyOn(chat, 'askAgent').mockImplementation((_input, observer) => {
    follow = observer;
    return new Promise((resolve) => {
      finish = resolve;
    });
  });
  const read = vi
    .spyOn(questionsApi, 'inConversation')
    .mockResolvedValue({ questions: [partial, sibling] });
  const { result, client } = setup();
  let pending!: Promise<unknown>;
  act(() => {
    pending = result.current.reply.mutateAsync({ id: wide.id, answer: { option: 0 } });
  });
  await waitFor(() => expect(follow).toBeDefined());
  const before = result.current.accessEpoch;
  await act(() => result.current.questions.refetch());
  expect(result.current.accessEpoch).not.toBe(before);
  expect(result.current.readUnavailable).toBe(false);
  expect(result.current.thread[0].answer?.rows).toEqual([['READABLE']]);
  expect(result.current.thread[0].answer?.message).toBe('');
  expect(result.current.thread[1]).toBe(sibling);
  const epoch = result.current.accessEpoch;
  await act(async () => {
    follow.changed(wide, {
      type: 'answer',
      question_id: wide.id,
      question: wide,
      answer: wide.answer,
    });
    follow.accepted?.({ ...wide, id: 'old-private-child' });
    finish(wide);
    await pending;
  });
  expect(result.current.thread).toEqual([partial, sibling]);
  await act(() => result.current.questions.refetch());
  expect(result.current.accessEpoch).toBe(epoch);
  const next = { ...partial, projection_scope: 'scope-b' };
  read.mockResolvedValue({ questions: [next, sibling] });
  await act(() => result.current.questions.refetch());
  expect(result.current.accessEpoch).not.toBe(epoch);
  const lastEpoch = result.current.accessEpoch;
  const restored = { ...wide, answer: { ...wide.answer!, message: 'FRESH-AUTHORIZED' } };
  read.mockResolvedValue({ questions: [restored, sibling] });
  await act(() => result.current.questions.refetch());
  await waitFor(() => expect(result.current.thread).toEqual([restored, sibling]));
  expect(result.current.accessEpoch).not.toBe(lastEpoch);
  client.clear();
});

test('a complete list at a new restriction boundary does not append missing old admissions', async () => {
  let follow!: Following, finish!: (question: Question) => void;
  vi.spyOn(chat, 'askAgent').mockImplementation((_input, observer) => {
    follow = observer;
    return new Promise((resolve) => {
      finish = resolve;
    });
  });
  vi.spyOn(questionsApi, 'inConversation').mockResolvedValue({ questions: [partial, sibling] });
  const { result, client } = setup();
  let pending!: Promise<unknown>;
  act(() => {
    pending = result.current.reply.mutateAsync({ id: wide.id, answer: { option: 0 } });
  });
  await waitFor(() => expect(follow).toBeDefined());
  act(() => follow.accepted?.({ ...wide, id: 'admitted-before-restriction' }));
  await waitFor(() => expect(result.current.thread).toHaveLength(3));
  await act(() => result.current.questions.refetch());
  expect(result.current.thread).toEqual([partial, sibling]);
  await act(async () => {
    finish(wide);
    await pending;
  });
  expect(result.current.thread).toEqual([partial, sibling]);
  client.clear();
});

test('an old full list cannot restore prose removed by a newer single-row projection', async () => {
  let finishList!: (value: { questions: Question[] }) => void;
  let finishSingle!: (value: Question) => void;
  vi.spyOn(questionsApi, 'inConversation').mockImplementation(
    () =>
      new Promise((resolve) => {
        finishList = resolve;
      }),
  );
  vi.spyOn(questionsApi, 'question').mockImplementation(
    () =>
      new Promise((resolve) => {
        finishSingle = resolve;
      }),
  );
  const { result, client } = setup([{ ...wide, status: 'running' }, sibling], false);
  await waitFor(() => expect(finishSingle).toBeDefined());
  let pending!: Promise<unknown>;
  act(() => {
    pending = result.current.questions.refetch();
  });
  await waitFor(() => expect(finishList).toBeDefined());
  await act(async () => finishSingle(partial));
  await waitFor(() => expect(result.current.thread[0].projection_scope).toBe('scope-a'));
  await act(async () => {
    finishList({ questions: [wide, sibling] });
    await pending;
  });
  expect(result.current.thread).toEqual([partial, sibling]);
  expect(result.current.thread[0].answer?.message).toBe('');
  client.clear();
});

test('a narrow observer started before fresh restoration cannot reapply the old projection', async () => {
  let follow!: Following, finish!: (question: Question) => void;
  vi.spyOn(chat, 'askAgent').mockImplementation((_input, observer) => {
    follow = observer;
    return new Promise((resolve) => {
      finish = resolve;
    });
  });
  const restored = { ...wide, answer: { ...wide.answer!, message: 'FRESH-RESTORED' } };
  vi.spyOn(questionsApi, 'inConversation').mockResolvedValue({ questions: [restored, sibling] });
  const { result, client } = setup([partial, sibling]);
  let pending!: Promise<unknown>;
  act(() => {
    pending = result.current.reply.mutateAsync({ id: wide.id, answer: { option: 0 } });
  });
  await waitFor(() => expect(follow).toBeDefined());
  const narrowEpoch = result.current.accessEpoch;
  await act(() => result.current.questions.refetch());
  await waitFor(() => expect(result.current.thread).toEqual([restored, sibling]));
  await act(async () => {
    follow.changed(wide, {
      type: 'answer',
      question_id: wide.id,
      question: partial,
      answer: partial.answer,
    });
    finish(partial);
    await pending;
  });
  expect(result.current.accessEpoch).not.toBe(narrowEpoch);
  await waitFor(() => expect(result.current.thread).toEqual([restored, sibling]));
  client.clear();
});

test('a complete restriction projection also clears an omitted locally accepted answer', async () => {
  const accepted = { ...wide, id: 'locally-accepted' };
  vi.spyOn(questionsApi, 'ask').mockResolvedValue(accepted);
  const read = vi
    .spyOn(questionsApi, 'inConversation')
    .mockResolvedValue({ questions: [wide, sibling] });
  const { result, client } = setup([wide, sibling], false);
  await act(() => result.current.ask.mutateAsync('new question'));
  await waitFor(() => expect(result.current.thread.some((q) => q.id === accepted.id)).toBe(true));
  read.mockResolvedValue({ questions: [partial, sibling] });
  await act(() => result.current.questions.refetch());
  expect(result.current.thread).toEqual([partial, sibling]);
  expect(result.current.pending).toBeNull();
  client.clear();
});

test('an authoritative unmarked answer event fences the narrow observer before later events', async () => {
  let follow!: Following, finish!: (question: Question) => void;
  vi.spyOn(chat, 'askAgent').mockImplementation((_input, observer) => {
    follow = observer;
    return new Promise((resolve) => {
      finish = resolve;
    });
  });
  const restored = { ...wide, answer: { ...wide.answer!, message: 'SSE-RESTORED' } };
  vi.spyOn(questionsApi, 'inConversation').mockResolvedValue({ questions: [restored, sibling] });
  const { result, client } = setup([partial, sibling]);
  let pending!: Promise<unknown>;
  act(() => {
    pending = result.current.reply.mutateAsync({ id: wide.id, answer: { option: 0 } });
  });
  await waitFor(() => expect(follow).toBeDefined());
  const narrowEpoch = result.current.accessEpoch;
  act(() =>
    follow.changed(wide, {
      type: 'answer',
      question_id: wide.id,
      question: restored,
      answer: restored.answer,
    }),
  );
  await waitFor(() => expect(result.current.thread).toEqual([restored, sibling]));
  expect(result.current.accessEpoch).not.toBe(narrowEpoch);
  await act(async () => {
    follow.changed(wide, {
      type: 'answer',
      question_id: wide.id,
      question: partial,
      answer: partial.answer,
    });
    finish(partial);
    await pending;
  });
  expect(result.current.thread).toEqual([restored, sibling]);
  client.clear();
});

test('absent and empty markers do not rotate an unmarked conversation', async () => {
  const empty = { ...wide, projection_scope: '', withheld: '' };
  const read = vi
    .spyOn(questionsApi, 'inConversation')
    .mockResolvedValue({ questions: [empty, sibling] });
  const { result, client } = setup([wide, sibling], false);
  const epoch = result.current.accessEpoch;
  await act(() => result.current.questions.refetch());
  expect(result.current.accessEpoch).toBe(epoch);
  read.mockResolvedValue({ questions: [wide, sibling] });
  await act(() => result.current.questions.refetch());
  expect(result.current.accessEpoch).toBe(epoch);
  client.clear();
});

test('a newly redacted result-ready projection fences old prose and observers', async () => {
  let follow!: Following;
  vi.spyOn(chat, 'askAgent').mockImplementation((_input, observer) => {
    follow = observer;
    return new Promise(() => {});
  });
  vi.spyOn(questionsApi, 'inConversation').mockImplementation(() => new Promise(() => {}));
  const { result, client } = setup();
  act(() => {
    result.current.reply.mutate({ id: wide.id, answer: { option: 0 } });
  });
  await waitFor(() => expect(follow).toBeDefined());
  const prior = result.current.accessEpoch;
  act(() =>
    follow.live?.({
      type: 'result_ready',
      turn_id: 'owner',
      part_id: wide.id,
      call_id: 'read-row',
      index: 0,
      of: 1,
      ready_at: wide.asked_at,
      elapsed_ms: 1,
      question: { ...partial, agent_turn_id: 'owner' },
    }),
  );
  expect(
    client.getQueryData<{ questions: Question[] }>(keys.conversation('p', 'c'))?.questions[0].answer
      ?.message,
  ).toBe('');
  expect(conversationEpochForTest(client)).not.toBe(prior);
  client.clear();
});

test('a result-ready boundary drops old ready siblings and rejects the old observer afterward', async () => {
  let follow!: Following;
  vi.spyOn(chat, 'askAgent').mockImplementation((_input, observer) => {
    follow = observer;
    return new Promise(() => {});
  });
  vi.spyOn(questionsApi, 'inConversation').mockImplementation(() => new Promise(() => {}));
  const { result, client } = setup();
  act(() => {
    result.current.reply.mutate({ id: wide.id, answer: { option: 0 } });
  });
  await waitFor(() => expect(follow).toBeDefined());
  const ready = (question: Question) => ({
    type: 'result_ready' as const,
    turn_id: 'owner',
    part_id: question.id,
    call_id: question.id,
    index: 0,
    of: 2,
    ready_at: question.asked_at,
    elapsed_ms: 1,
    question: { ...question, agent_turn_id: 'owner' },
  });
  act(() => follow.live?.(ready({ ...wide, id: 'old-ready-sibling' })));
  await waitFor(() => expect(result.current.live.owner?.ready).toHaveLength(1));
  act(() => follow.live?.(ready(partial)));
  await waitFor(() => expect(result.current.live.owner?.ready).toHaveLength(1));
  expect(result.current.live.owner.ready[0].part_id).toBe(wide.id);
  expect(result.current.live.owner.ready[0].question.answer?.message).toBe('');
  act(() => {
    follow.live?.(ready(wide));
    follow.changed(wide, {
      type: 'answer',
      question_id: wide.id,
      question: wide,
      answer: wide.answer,
    });
    follow.accepted?.({ ...wide, id: 'late-private' });
  });
  expect(
    client.getQueryData<{ questions: Question[] }>(keys.conversation('p', 'c'))?.questions[0].answer
      ?.message,
  ).toBe('');
  expect(JSON.stringify(result.current.live)).not.toContain('PRIVATE-PROSE');
  expect(result.current.thread.find((q) => q.id === 'late-private')).toBeUndefined();
  client.clear();
});

test('a recovery result-ready event restores the cached child and fences the narrow observer', async () => {
  let follow!: Following;
  vi.spyOn(chat, 'askAgent').mockImplementation((_input, observer) => {
    follow = observer;
    return new Promise(() => {});
  });
  vi.spyOn(questionsApi, 'inConversation').mockImplementation(() => new Promise(() => {}));
  const { result, client } = setup([partial, sibling]);
  act(() => {
    result.current.reply.mutate({ id: wide.id, answer: { option: 0 } });
  });
  await waitFor(() => expect(follow).toBeDefined());
  const before = result.current.accessEpoch;
  const restored = {
    ...wide,
    agent_turn_id: 'owner',
    answer: { ...wide.answer!, message: 'FRESH-RECOVERY' },
  };
  const ready = (question: Question) => ({
    type: 'result_ready' as const,
    turn_id: 'owner',
    part_id: wide.id,
    call_id: 'row',
    index: 0,
    of: 1,
    ready_at: wide.asked_at,
    elapsed_ms: 1,
    question,
  });
  act(() => follow.live?.(ready(restored)));
  await waitFor(() => expect(result.current.thread[0]).toEqual(restored));
  expect(result.current.accessEpoch).not.toBe(before);
  act(() => follow.live?.(ready(partial)));
  expect(result.current.thread[0]).toEqual(restored);
  expect(result.current.live.owner?.ready[0].question).toEqual(restored);
  client.clear();
});
