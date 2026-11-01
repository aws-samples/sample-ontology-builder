import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, expect, test, vi } from 'vitest';
import { ApiError } from '../../lib/api';
import { agentTurns, type AgentTurn } from '../../lib/agentChat';
import * as agentChat from '../../lib/agentChat';
import type { Following } from '../../lib/answerStream';
import {
  blockedConversationRead,
  conversationEpoch,
  revokeConversationEpoch,
  transientConversationError,
  type ConversationRead,
} from '../../lib/conversation-read';
import { keys } from '../../lib/query-keys';
import { questionsApi, sending, type Question } from '../../lib/questions';
import { useQuestionLifecycle } from './useQuestionLifecycle';

const noop = () => {};
const old: Question = {
  ...sending('private previous question', 'c'),
  id: 'old',
  status: 'chat',
};
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});
function setup(useAgent = false, initial: Question[] = [old]) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  });
  client.setQueryData(keys.conversations('p'), { conversations: [] });
  client.setQueryData(keys.conversation('p', 'c'), { questions: initial });
  client.setQueryData(keys.agentTurns('p', 'c'), { turns: [] });
  const view = renderHook(
    () =>
      useQuestionLifecycle({
        projectId: 'p',
        enabled: true,
        current: 'c',
        setCurrent: noop,
        model: 'test',
        setText: noop,
        useAgent,
      }),
    {
      wrapper: ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      ),
    },
  );
  return { ...view, client };
}

test('an older successful list cannot undo an access denial written while it was in flight', async () => {
  let finish!: (value: { questions: Question[] }) => void;
  const read = vi.spyOn(questionsApi, 'inConversation').mockImplementation(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  const { result, client } = setup();
  let pending!: Promise<unknown>;
  act(() => {
    pending = result.current.questions.refetch();
  });
  await waitFor(() => expect(read).toHaveBeenCalledOnce());
  const denied = blockedConversationRead(
    new ApiError(403, 'Access changed'),
    revokeConversationEpoch(client, 'p', 'c'),
  );
  act(() => client.setQueryData(keys.conversation('p', 'c'), denied));
  await act(async () => {
    finish({ questions: [old] });
    await pending;
  });
  await waitFor(() => expect(result.current.readUnavailable).toBe(true));
  expect(result.current.thread).toEqual([]);
  expect(client.getQueryData<ConversationRead>(keys.conversation('p', 'c'))?.blockedRead).toBe(
    denied.blockedRead,
  );
  const fresh = { ...old, id: 'fresh', question: 'fresh authorized question' };
  read.mockResolvedValue({ questions: [fresh] });
  await act(() => result.current.questions.refetch());
  await waitFor(() => expect(result.current.readUnavailable).toBe(false));
  expect(result.current.thread).toEqual([fresh]);
  client.clear();
});

test('an accepted reply arriving after denial cannot refill protected conversation data', async () => {
  let finish!: (value: Question) => void;
  const reply = vi.spyOn(questionsApi, 'reply').mockImplementation(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  const read = vi
    .spyOn(questionsApi, 'inConversation')
    .mockRejectedValue(new ApiError(403, 'Access changed'));
  const { result, client } = setup();
  let pending!: Promise<unknown>;
  act(() => {
    pending = result.current.reply.mutateAsync({
      id: old.id,
      answer: { option: 0 },
    });
  });
  await waitFor(() => expect(reply).toHaveBeenCalledOnce());
  await act(() => result.current.questions.refetch());
  await waitFor(() => expect(result.current.readUnavailable).toBe(true));
  read.mockRejectedValue(new ApiError(504, 'Temporary timeout'));
  await act(async () => {
    finish({ ...old, id: 'late-reply', status: 'answered' });
    await pending;
  });
  expect(result.current.thread).toEqual([]);
  await waitFor(() => expect(result.current.readUnavailable).toBe(true));
  expect(client.getQueryData<ConversationRead>(keys.conversation('p', 'c'))?.questions).toEqual([]);
  client.clear();
});

test('only network and temporary server/rate failures permit retained content', () => {
  for (const status of [408, 429, 500, 502, 503, 504])
    expect(transientConversationError(new ApiError(status, 'Temporary'))).toBe(true);
  for (const status of [400, 401, 403, 404, 410, 422])
    expect(transientConversationError(new ApiError(status, 'Unavailable'))).toBe(false);
  expect(transientConversationError(new TypeError('Network failure'))).toBe(true);
  expect(transientConversationError('unknown failure')).toBe(false);
});

test('an old list cannot replace a fresh authorized read after a denial and recovery', async () => {
  let finish!: (value: { questions: Question[] }) => void;
  const read = vi.spyOn(questionsApi, 'inConversation').mockImplementation(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  const { result, client } = setup();
  let pending!: Promise<unknown>;
  act(() => {
    pending = result.current.questions.refetch();
  });
  await waitFor(() => expect(read).toHaveBeenCalledOnce());
  const denied = blockedConversationRead(
    new ApiError(403, 'Access changed'),
    revokeConversationEpoch(client, 'p', 'c'),
  );
  const fresh = { ...old, id: 'fresh', question: 'Fresh authorized question' };
  act(() => {
    client.setQueryData(keys.conversation('p', 'c'), denied);
    client.setQueryData<ConversationRead>(keys.conversation('p', 'c'), {
      questions: [fresh],
      accessEpoch: denied.accessEpoch,
    });
  });
  await act(async () => {
    finish({ questions: [old] });
    await pending;
  });
  await waitFor(() => expect(result.current.thread).toEqual([fresh]));
  expect(client.getQueryData<ConversationRead>(keys.conversation('p', 'c'))?.accessEpoch).toBe(
    denied.accessEpoch,
  );
  client.clear();
});

test('an old turn list cannot reintroduce private steps after the conversation is authorized again', async () => {
  let finish!: (value: { turns: AgentTurn[] }) => void;
  const read = vi.spyOn(agentTurns, 'list').mockImplementation(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  const { result, client } = setup(true);
  let pending!: Promise<unknown>;
  act(() => {
    pending = client.refetchQueries({
      queryKey: keys.agentTurns('p', 'c'),
      exact: true,
    });
  });
  await waitFor(() => expect(read).toHaveBeenCalledOnce());
  const denied = blockedConversationRead(
    new ApiError(403, 'Access changed'),
    revokeConversationEpoch(client, 'p', 'c'),
  );
  const fresh = { ...old, id: 'fresh', question: 'Fresh authorized question' };
  act(() => {
    client.setQueryData(keys.conversation('p', 'c'), denied);
    client.setQueryData<ConversationRead>(keys.conversation('p', 'c'), {
      questions: [fresh],
      accessEpoch: denied.accessEpoch,
    });
  });
  const privateTurn: AgentTurn = {
    id: old.id,
    conversation_id: 'c',
    status: 'completed',
    cancel_requested: false,
    created_at: old.asked_at,
    finished_at: old.asked_at,
    model_id: 'test',
    calls: [],
    question_ids: [old.id],
    model_calls: 1,
    input_tokens: 0,
    output_tokens: 0,
    model_usd: 0,
    revision: 1,
    withheld: '',
    draft: 'Private old steps',
  };
  const freshTurn = {
    ...privateTurn,
    id: 'fresh',
    question_ids: ['fresh'],
    draft: 'Fresh authorized steps',
  };
  act(() => client.setQueryData(keys.agentTurns('p', 'c'), { turns: [freshTurn] }));
  await act(async () => {
    finish({ turns: [privateTurn] });
    await pending;
  });
  await waitFor(() => expect(result.current.thread).toEqual([fresh]));
  expect(result.current.turns).toEqual([freshTurn]);
  expect(client.getQueryData(keys.agentTurns('p', 'c'))).toEqual({
    turns: [freshTurn],
  });
  client.clear();
});

const narrowed = { ...old, withheld: 'access.narrowed', answer: null };
const wide = {
  ...old,
  status: 'answered' as const,
  answer: {
    question: old.question,
    status: 'answered' as const,
    spec: null,
    sql: '',
    columns: ['secret'],
    rows: [['OLD-PRIVATE']],
    notes: [],
    message: '',
    clarification: null,
    knowledge_version: 1,
    elapsed_ms: {},
    scanned_bytes: 0,
  },
};

test('a reply accepted before denial cannot reinsert old rows after a narrowed recovery', async () => {
  let finish!: (value: Question) => void;
  const reply = vi.spyOn(questionsApi, 'reply').mockImplementation(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  const read = vi
    .spyOn(questionsApi, 'inConversation')
    .mockRejectedValue(new ApiError(403, 'Access changed'));
  const { result, client } = setup();
  let pending!: Promise<unknown>;
  act(() => {
    pending = result.current.reply.mutateAsync({
      id: old.id,
      answer: { option: 0 },
    });
  });
  await waitFor(() => expect(reply).toHaveBeenCalledOnce());
  await act(() => result.current.questions.refetch());
  await waitFor(() => expect(result.current.readUnavailable).toBe(true));
  read.mockResolvedValue({ questions: [narrowed] });
  await act(() => result.current.questions.refetch());
  await waitFor(() => expect(result.current.thread).toEqual([narrowed]));
  const reads = read.mock.calls.length;
  await act(async () => {
    finish({ ...wide, id: 'late-private-child' });
    await pending;
  });
  expect(result.current.thread).toEqual([narrowed]);
  expect(client.getQueryData<ConversationRead>(keys.conversation('p', 'c'))?.questions).toEqual([
    narrowed,
  ]);
  expect(read).toHaveBeenCalledTimes(reads);
  client.clear();
});

test('a stale failing list cannot re-block a successfully narrowed recovery', async () => {
  let fail!: (error: unknown) => void;
  const read = vi.spyOn(questionsApi, 'inConversation').mockImplementation(
    () =>
      new Promise((_, reject) => {
        fail = reject;
      }),
  );
  const { result, client } = setup();
  let pending!: Promise<unknown>;
  act(() => {
    pending = result.current.questions.refetch();
  });
  await waitFor(() => expect(read).toHaveBeenCalledOnce());
  const denied = blockedConversationRead(
    new ApiError(403, 'Access changed'),
    revokeConversationEpoch(client, 'p', 'c'),
  );
  act(() => {
    client.setQueryData(keys.conversation('p', 'c'), denied);
    client.setQueryData<ConversationRead>(keys.conversation('p', 'c'), {
      questions: [narrowed],
      accessEpoch: denied.accessEpoch,
    });
  });
  await act(async () => {
    fail(new ApiError(403, 'Old refusal'));
    await pending;
  });
  await waitFor(() => expect(result.current.thread).toEqual([narrowed]));
  expect(result.current.readUnavailable).toBe(false);
  expect(result.current.questions.isError).toBe(false);
  client.clear();
});

test('every pre-denial stream callback stays inert after a narrowed recovery', async () => {
  let follow!: Following;
  let finish!: (value: Question) => void;
  const ask = vi.spyOn(agentChat, 'askAgent').mockImplementation((_, observer) => {
    follow = observer;
    return new Promise((resolve) => {
      finish = resolve;
    });
  });
  const read = vi.spyOn(questionsApi, 'inConversation').mockResolvedValue({ questions: [old] });
  vi.spyOn(agentTurns, 'list').mockResolvedValue({ turns: [] });
  const { result, client } = setup(true);
  let pending!: Promise<unknown>;
  act(() => {
    pending = result.current.reply.mutateAsync({
      id: old.id,
      answer: { option: 0 },
    });
  });
  await waitFor(() => expect(ask).toHaveBeenCalledOnce());
  const turn: AgentTurn = {
    id: old.id,
    conversation_id: 'c',
    status: 'completed',
    cancel_requested: false,
    created_at: old.asked_at,
    finished_at: old.asked_at,
    model_id: 'test',
    calls: [],
    question_ids: [old.id],
    model_calls: 1,
    input_tokens: 0,
    output_tokens: 0,
    model_usd: 0,
    revision: 1,
    withheld: '',
    draft: 'Private old steps',
  };
  act(() => {
    follow.accepted?.(old);
    follow.live?.({
      type: 'narration',
      turn_id: old.id,
      sequence: 1,
      source: 'agent',
      kind: 'text',
      text: 'Private old narration',
      words: {},
      language: 'en',
      at: old.asked_at,
      final: false,
    });
  });
  await waitFor(() =>
    expect(result.current.live[old.id]?.narration?.[0].text).toBe('Private old narration'),
  );
  read.mockRejectedValue(new ApiError(403, 'Access changed'));
  await act(() => result.current.questions.refetch());
  await waitFor(() => expect(result.current.readUnavailable).toBe(true));
  read.mockResolvedValue({ questions: [narrowed] });
  await act(() => result.current.questions.refetch());
  await waitFor(() => expect(result.current.thread).toEqual([narrowed]));
  expect(result.current.live).toEqual({});
  await act(async () => {
    follow.changed(old, {
      type: 'answer',
      question_id: old.id,
      answer: wide.answer,
      question: wide,
    });
    follow.agent?.({ ...turn, revision: 999 });
    follow.accepted?.({ ...wide, id: 'late-private-child' });
    follow.live?.({
      type: 'result_ready',
      turn_id: old.id,
      part_id: wide.id,
      call_id: 'old-call',
      index: 0,
      of: 1,
      ready_at: old.asked_at,
      elapsed_ms: 1,
      question: wide,
    });
    follow.connection?.(old, 'live');
    follow.ended(old);
    finish({ ...wide, id: 'late-private-child' });
    await pending;
  });
  expect(result.current.thread).toEqual([narrowed]);
  expect(result.current.turns).toEqual([]);
  expect(result.current.live).toEqual({});
  expect(result.current.connections).toEqual({});
  expect(client.getQueryData<ConversationRead>(keys.conversation('p', 'c'))?.questions).toEqual([
    narrowed,
  ]);
  client.clear();
});

test('a cancelled old refusal cannot overwrite a newer successful snapshot', async () => {
  let fail!: (error: unknown) => void;
  const read = vi.spyOn(questionsApi, 'inConversation').mockImplementation(
    () =>
      new Promise((_, reject) => {
        fail = reject;
      }),
  );
  const { result, client } = setup();
  let pending!: Promise<unknown>;
  act(() => {
    pending = result.current.questions.refetch();
  });
  await waitFor(() => expect(read).toHaveBeenCalledOnce());
  await act(() =>
    client.cancelQueries({
      queryKey: keys.conversation('p', 'c'),
      exact: true,
    }),
  );
  act(() =>
    client.setQueryData<ConversationRead>(keys.conversation('p', 'c'), {
      questions: [narrowed],
    }),
  );
  await act(async () => {
    fail(new ApiError(403, 'Old refusal'));
    await pending;
  });
  await waitFor(() => expect(result.current.thread).toEqual([narrowed]));
  expect(result.current.readUnavailable).toBe(false);
  expect(result.current.questions.isError).toBe(false);
  client.clear();
});

test('a denied conversation keeps its new epoch after cache eviction and remount', async () => {
  let follow!: Following;
  let finish!: (question: Question) => void;
  vi.spyOn(questionsApi, 'conversations').mockResolvedValue({
    conversations: [],
  });
  vi.spyOn(agentTurns, 'list').mockResolvedValue({ turns: [] });
  const ask = vi.spyOn(agentChat, 'askAgent').mockImplementation((_, observer) => {
    follow = observer;
    return new Promise((resolve) => {
      finish = resolve;
    });
  });
  const read = vi.spyOn(questionsApi, 'inConversation').mockResolvedValue({ questions: [old] });
  const first = setup(true);
  const before = conversationEpoch(first.client, 'p', 'c');
  let pending!: Promise<unknown>;
  act(() => {
    pending = first.result.current.reply.mutateAsync({
      id: old.id,
      answer: { option: 0 },
    });
  });
  await waitFor(() => expect(ask).toHaveBeenCalledOnce());
  read.mockRejectedValue(new ApiError(403, 'Access changed'));
  await act(() => first.result.current.questions.refetch());
  await waitFor(() => expect(first.result.current.readUnavailable).toBe(true));
  const denied = conversationEpoch(first.client, 'p', 'c');
  expect(denied).not.toBe(before);
  first.unmount();
  first.client.removeQueries({
    queryKey: keys.conversation('p', 'c'),
    exact: true,
  });
  expect(conversationEpoch(first.client, 'p', 'c')).toBe(denied);
  read.mockResolvedValue({ questions: [narrowed] });
  const second = renderHook(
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
        <QueryClientProvider client={first.client}>{children}</QueryClientProvider>
      ),
    },
  );
  await waitFor(() => expect(second.result.current.thread).toEqual([narrowed]));
  await act(async () => {
    follow.changed(old, {
      type: 'answer',
      question_id: old.id,
      answer: wide.answer,
      question: wide,
    });
    follow.accepted?.({ ...wide, id: 'old-late-child' });
    finish({ ...wide, id: 'old-late-child' });
    await pending;
  });
  expect(second.result.current.thread).toEqual([narrowed]);
  // The recovered per-row restriction may add a stricter boundary; neither may
  // reattach an observer from before the original denial.
  expect(second.result.current.accessEpoch).not.toBe(before);
  first.client.clear();
});

test('a metadata list begun before denial cannot revive its old conversation title', async () => {
  let finish!: (read: {
    conversations: {
      id: string;
      title: string;
      created_at: string;
      updated_at: string;
    }[];
  }) => void;
  const list = vi.spyOn(questionsApi, 'conversations').mockImplementation(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  vi.spyOn(questionsApi, 'inConversation').mockRejectedValue(new ApiError(403, 'Access changed'));
  const { result, client } = setup();
  const title = {
    id: 'c',
    title: 'PRIVATE CONVERSATION TITLE',
    created_at: '',
    updated_at: '',
  };
  act(() => client.setQueryData(keys.conversations('p'), { conversations: [title] }));
  let pending!: Promise<unknown>;
  act(() => {
    pending = result.current.conversations.refetch();
  });
  await waitFor(() => expect(list).toHaveBeenCalledOnce());
  await act(() => result.current.questions.refetch());
  await waitFor(() => expect(result.current.readUnavailable).toBe(true));
  await act(async () => {
    finish({ conversations: [title] });
    await pending;
  });
  expect(client.getQueryData(keys.conversations('p'))).toEqual({
    conversations: [],
  });
  client.clear();
});

const readableSibling = {
  ...old,
  id: 'readable-sibling',
  question: 'Still readable',
};

test('a full list begun before a per-row withheld read cannot revive that row', async () => {
  let finishList!: (value: { questions: Question[] }) => void;
  let finishSingle!: (value: Question) => void;
  const read = vi.spyOn(questionsApi, 'inConversation').mockImplementation(
    () =>
      new Promise((resolve) => {
        finishList = resolve;
      }),
  );
  const single = vi.spyOn(questionsApi, 'question').mockImplementation(
    () =>
      new Promise((resolve) => {
        finishSingle = resolve;
      }),
  );
  const running: Question = { ...old, status: 'running', answer: null };
  const { result, client } = setup(false, [running, readableSibling]);
  await waitFor(() => expect(single).toHaveBeenCalledOnce());
  let pending!: Promise<unknown>;
  act(() => {
    pending = result.current.questions.refetch();
  });
  await waitFor(() => expect(read).toHaveBeenCalledOnce());
  await act(async () => {
    finishSingle(narrowed);
  });
  await waitFor(() =>
    expect(result.current.thread.find((q) => q.id === old.id)?.withheld).toBe('access.narrowed'),
  );
  await act(async () => {
    finishList({ questions: [wide, readableSibling] });
    await pending;
  });
  expect(result.current.readUnavailable).toBe(false);
  expect(
    client
      .getQueryData<ConversationRead>(keys.conversation('p', 'c'))
      ?.questions.find((q) => q.id === old.id)?.withheld,
  ).toBe('access.narrowed');
  expect(result.current.thread.find((q) => q.id === old.id)?.withheld).toBe('access.narrowed');
  expect(result.current.thread.find((q) => q.id === readableSibling.id)).toEqual(readableSibling);
  expect(JSON.stringify(result.current.thread)).not.toContain('OLD-PRIVATE');
  client.clear();
});

test('a pre-existing stream cannot revive a row hidden by a successful list read', async () => {
  let follow!: Following;
  let finish!: (value: Question) => void;
  const ask = vi.spyOn(agentChat, 'askAgent').mockImplementation((_, observer) => {
    follow = observer;
    return new Promise((resolve) => {
      finish = resolve;
    });
  });
  vi.spyOn(questionsApi, 'inConversation').mockResolvedValue({
    questions: [narrowed, readableSibling],
  });
  vi.spyOn(agentTurns, 'list').mockResolvedValue({ turns: [] });
  const { result, client } = setup(true, [wide, readableSibling]);
  let pending!: Promise<unknown>;
  act(() => {
    pending = result.current.reply.mutateAsync({
      id: old.id,
      answer: { option: 0 },
    });
  });
  await waitFor(() => expect(ask).toHaveBeenCalledOnce());
  await act(() => result.current.questions.refetch());
  await waitFor(() =>
    expect(result.current.thread.find((q) => q.id === old.id)?.withheld).toBe('access.narrowed'),
  );
  act(() => {
    follow.changed(old, {
      type: 'answer',
      question_id: old.id,
      answer: wide.answer,
      question: wide,
    });
  });
  expect(
    client
      .getQueryData<ConversationRead>(keys.conversation('p', 'c'))
      ?.questions.find((q) => q.id === old.id)?.withheld,
  ).toBe('access.narrowed');
  await act(async () => {
    finish(wide);
    await pending;
  });
  expect(result.current.readUnavailable).toBe(false);
  expect(
    client
      .getQueryData<ConversationRead>(keys.conversation('p', 'c'))
      ?.questions.find((q) => q.id === old.id)?.withheld,
  ).toBe('access.narrowed');
  expect(result.current.thread.find((q) => q.id === old.id)?.withheld).toBe('access.narrowed');
  expect(result.current.thread.find((q) => q.id === readableSibling.id)).toEqual(readableSibling);
  expect(JSON.stringify(result.current.thread)).not.toContain('OLD-PRIVATE');
  client.clear();
});

test('a fresh list begun after a withheld projection can restore newly authorized rows', async () => {
  const fresh = {
    ...wide,
    answer: { ...wide.answer!, rows: [['NEW-AUTHORIZED']] },
  };
  const read = vi
    .spyOn(questionsApi, 'inConversation')
    .mockResolvedValue({ questions: [fresh, readableSibling] });
  const { result, client } = setup(false, [narrowed, readableSibling]);
  await act(() => result.current.questions.refetch());
  await waitFor(() => expect(result.current.thread.find((q) => q.id === old.id)).toEqual(fresh));
  expect(read).toHaveBeenCalledOnce();
  expect(result.current.thread.find((q) => q.id === readableSibling.id)).toEqual(readableSibling);
  client.clear();
});

test('repeated per-row restrictions preserve sibling data without rotating or restarting again', async () => {
  vi.spyOn(questionsApi, 'inConversation').mockResolvedValue({
    questions: [narrowed, readableSibling],
  });
  const { result, client } = setup(false, [wide, readableSibling]);
  const before = result.current.accessEpoch;
  await act(() => result.current.questions.refetch());
  await waitFor(() => expect(result.current.accessEpoch).not.toBe(before));
  const restricted = result.current.accessEpoch;
  await act(() => result.current.questions.refetch());
  expect(result.current.accessEpoch).toBe(restricted);
  expect(result.current.readUnavailable).toBe(false);
  expect(result.current.thread.find((q) => q.id === readableSibling.id)).toEqual(readableSibling);
  client.clear();
});

const cachedTurn = (question: Question): AgentTurn => ({
  id: question.id,
  conversation_id: question.conversation_id,
  status: 'completed',
  cancel_requested: false,
  created_at: question.asked_at,
  finished_at: question.asked_at,
  model_id: 'test',
  calls: [],
  question_ids: [question.id],
  model_calls: 1,
  input_tokens: 0,
  output_tokens: 0,
  model_usd: 0,
  revision: 1,
  withheld: '',
  draft: question.id === old.id ? 'OLD-PRIVATE' : 'Readable sibling steps',
});

test('partial restrictions fence old turn and live caches while retaining a readable sibling', async () => {
  let follow!: Following;
  let finish!: (value: Question) => void;
  const ask = vi.spyOn(agentChat, 'askAgent').mockImplementation((_, observer) => {
    follow = observer;
    return new Promise((resolve) => {
      finish = resolve;
    });
  });
  vi.spyOn(questionsApi, 'inConversation').mockResolvedValue({
    questions: [narrowed, readableSibling],
  });
  const publicTurn = cachedTurn(readableSibling);
  vi.spyOn(agentTurns, 'list').mockResolvedValue({ turns: [publicTurn] });
  const { result, client } = setup(true, [wide, readableSibling]);
  let pending!: Promise<unknown>;
  act(() => {
    pending = result.current.reply.mutateAsync({ id: old.id, answer: { option: 0 } });
  });
  await waitFor(() => expect(ask).toHaveBeenCalledOnce());
  const ready = (question: Question) => ({
    type: 'result_ready' as const,
    turn_id: question.id,
    part_id: question.id,
    call_id: question.id,
    index: 0,
    of: 1,
    ready_at: question.asked_at,
    elapsed_ms: 1,
    question,
  });
  act(() => {
    follow.agent?.(cachedTurn(wide));
    follow.agent?.(publicTurn);
    follow.live?.(ready(wide));
    follow.live?.(ready(readableSibling));
  });
  await waitFor(() => expect(result.current.live[old.id]?.ready).toHaveLength(1));
  await act(() => result.current.questions.refetch());
  await waitFor(() =>
    expect(result.current.thread.find((q) => q.id === old.id)?.withheld).toBe('access.narrowed'),
  );
  expect(result.current.live[old.id]).toBeUndefined();
  expect(result.current.live[readableSibling.id]?.ready).toHaveLength(1);
  expect(result.current.turns.some((turn) => turn.id === old.id)).toBe(false);
  expect(result.current.turns.find((turn) => turn.id === readableSibling.id)).toEqual(publicTurn);
  await act(async () => {
    follow.agent?.({ ...cachedTurn(wide), revision: 999 });
    follow.live?.(ready(wide));
    follow.changed(old, {
      type: 'answer',
      question_id: old.id,
      answer: wide.answer,
      question: wide,
    });
    follow.connection?.(old, 'live');
    follow.accepted?.({ ...wide, id: 'late-private' });
    finish(wide);
    await pending;
  });
  expect(JSON.stringify(result.current.live)).not.toContain('OLD-PRIVATE');
  expect(JSON.stringify(result.current.turns)).not.toContain('OLD-PRIVATE');
  expect(JSON.stringify(result.current.thread)).not.toContain('OLD-PRIVATE');
  expect(result.current.live[readableSibling.id]?.ready).toHaveLength(1);
  client.clear();
});

test('a readable running sibling reconnects under the new epoch without submitting a question', async () => {
  const running: Question = { ...readableSibling, status: 'running', answer: null };
  const turn: AgentTurn = { ...cachedTurn(running), status: 'running', finished_at: null };
  vi.spyOn(questionsApi, 'question').mockResolvedValue(running);
  vi.spyOn(questionsApi, 'inConversation').mockResolvedValue({ questions: [narrowed, running] });
  vi.spyOn(agentTurns, 'list').mockResolvedValue({ turns: [turn] });
  const ask = vi.spyOn(agentChat, 'askAgent');
  const resume = vi.spyOn(agentChat, 'resumeAgent').mockImplementation((_, question, following) => {
    following.connection?.(question, 'live');
    return Promise.resolve();
  });
  const { result, client } = setup(true, [wide, running]);
  act(() => client.setQueryData(keys.agentTurns('p', 'c'), { turns: [turn] }));
  await waitFor(() => expect(resume).toHaveBeenCalledOnce());
  const firstEpoch = resume.mock.calls[0][2].accessEpoch;
  await act(() => result.current.questions.refetch());
  await waitFor(() => expect(resume).toHaveBeenCalledTimes(2));
  expect(resume.mock.calls[1][1].id).toBe(running.id);
  expect(resume.mock.calls[1][2].accessEpoch).not.toBe(firstEpoch);
  await act(() => result.current.questions.refetch());
  expect(resume).toHaveBeenCalledTimes(2);
  expect(ask).not.toHaveBeenCalled();
  client.clear();
});

test('an old turn-list response cannot refill drafts after a partial access boundary', async () => {
  let finish!: (value: { turns: AgentTurn[] }) => void;
  const list = vi.spyOn(agentTurns, 'list').mockResolvedValue({ turns: [] });
  list.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  vi.spyOn(questionsApi, 'inConversation').mockResolvedValue({
    questions: [narrowed, readableSibling],
  });
  const { result, client } = setup(true, [wide, readableSibling]);
  let pending!: Promise<unknown>;
  act(() => {
    pending = client.refetchQueries({ queryKey: keys.agentTurns('p', 'c'), exact: true });
  });
  await waitFor(() => expect(list).toHaveBeenCalledOnce());
  await act(() => result.current.questions.refetch());
  await act(async () => {
    finish({ turns: [cachedTurn(wide)] });
    await pending;
  });
  expect(client.getQueryData<{ turns: AgentTurn[] }>(keys.agentTurns('p', 'c'))?.turns).toEqual([]);
  expect(result.current.thread.find((q) => q.id === readableSibling.id)).toEqual(readableSibling);
  client.clear();
});

test('a partial access boundary survives cache eviction and blocks the old stream after remount', async () => {
  let follow!: Following;
  let finish!: (value: Question) => void;
  vi.spyOn(agentChat, 'askAgent').mockImplementation((_, observer) => {
    follow = observer;
    return new Promise((resolve) => {
      finish = resolve;
    });
  });
  vi.spyOn(questionsApi, 'conversations').mockResolvedValue({ conversations: [] });
  vi.spyOn(questionsApi, 'inConversation').mockResolvedValue({
    questions: [narrowed, readableSibling],
  });
  vi.spyOn(agentTurns, 'list').mockResolvedValue({ turns: [] });
  const first = setup(true, [wide, readableSibling]);
  const oldEpoch = first.result.current.accessEpoch;
  let pending!: Promise<unknown>;
  act(() => {
    pending = first.result.current.reply.mutateAsync({ id: old.id, answer: { option: 0 } });
  });
  await waitFor(() => expect(follow).toBeDefined());
  await act(() => first.result.current.questions.refetch());
  await waitFor(() => expect(first.result.current.accessEpoch).not.toBe(oldEpoch));
  const restrictedEpoch = conversationEpoch(first.client, 'p', 'c');
  first.unmount();
  first.client.removeQueries({ queryKey: keys.conversation('p', 'c'), exact: true });
  expect(conversationEpoch(first.client, 'p', 'c')).toBe(restrictedEpoch);
  const second = renderHook(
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
        <QueryClientProvider client={first.client}>{children}</QueryClientProvider>
      ),
    },
  );
  await waitFor(() => expect(second.result.current.thread).toEqual([narrowed, readableSibling]));
  await act(async () => {
    follow.changed(old, {
      type: 'answer',
      question_id: old.id,
      answer: wide.answer,
      question: wide,
    });
    follow.accepted?.({ ...wide, id: 'late-private' });
    finish(wide);
    await pending;
  });
  expect(second.result.current.thread).toEqual([narrowed, readableSibling]);
  expect(JSON.stringify(first.client.getQueryData(keys.conversation('p', 'c')))).not.toContain(
    'OLD-PRIVATE',
  );
  first.client.clear();
});
