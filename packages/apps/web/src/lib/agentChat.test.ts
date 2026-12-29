import { afterEach, expect, test, vi } from 'vitest';
import { QueryClient } from '@tanstack/react-query';
import { conversationEpoch, revokeConversationEpoch } from './conversation-read';
import {
  agentChat,
  agentTurns,
  askAgent,
  mergeTurns,
  resumeAgent,
  setAgentChat,
  type AgentTurn,
} from './agentChat';
import type { Question } from './questions';
import { waitUntil } from '../test-wait';

const question = {
  id: 'turn-1',
  question: '지표 정의',
  conversation_id: 'c1',
  status: 'running',
  asked_at: '2026-10-11T00:00:00Z',
  finished_at: null,
  answer: null,
  error: '',
  term_answer: null,
  knowledge_added: null,
} as Question;
const turn = {
  id: question.id,
  conversation_id: 'c1',
  status: 'running',
  cancel_requested: false,
  created_at: question.asked_at,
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
afterEach(() => {
  vi.unstubAllGlobals();
  setAgentChat(undefined, false);
});

test('agent chat is opt-in and accepts only the true flag', () => {
  expect(agentChat()).toBe(false);
  setAgentChat(undefined, undefined);
  expect(agentChat()).toBe(false);
  setAgentChat(undefined, true);
  expect(agentChat()).toBe(true);
});

test('a delayed list response cannot erase an accepted turn or newer streamed text', () => {
  const latest = {
    ...turn,
    status: 'running',
    revision: 5,
    draft: '새로 도착한 답변',
  } as AgentTurn;
  const stale = { ...latest, revision: 2, draft: '' };
  expect(mergeTurns([stale], [latest])).toEqual([latest]);
  expect(mergeTurns([], [latest])).toEqual([latest]);
  const withheld = { ...stale, withheld: 'access.narrowed', draft: '' };
  expect(mergeTurns([withheld], [latest])).toEqual([withheld]);
});

test('a stream ending without done reports disconnection instead of claiming completion', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(
      async () =>
        new Response(`data: ${JSON.stringify({ type: 'agent_turn', turn })}\n\n`, {
          headers: { 'content-type': 'text/event-stream' },
        }),
    ),
  );
  const following = {
    changed: vi.fn(),
    ended: vi.fn(),
    connection: vi.fn(),
    agent: vi.fn(),
  };
  await expect(resumeAgent('p1', question, following)).rejects.toThrow();
  expect(following.connection).toHaveBeenLastCalledWith(question, 'disconnected');
  expect(following.ended).toHaveBeenCalledOnce();
});

test('the turn is recorded before the runtime starts and reconnect uses that ID', async () => {
  const requests: { url: string; body: Record<string, unknown> }[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init: RequestInit) => {
      requests.push({ url, body: JSON.parse(String(init.body)) });
      if (url.endsWith('/turns')) return Response.json({ turn, question });
      const final = { ...question, status: 'chat', answer: null };
      return new Response(
        [
          { type: 'agent_turn', turn },
          { type: 'answer', question_id: question.id, question: final, answer: null },
          { type: 'done', question_id: question.id },
        ]
          .map((e) => `data: ${JSON.stringify(e)}\n\n`)
          .join(''),
        {
          headers: { 'content-type': 'text/event-stream' },
        },
      );
    }),
  );
  const following = { accepted: vi.fn(), changed: vi.fn(), ended: vi.fn(), agent: vi.fn() };
  expect(
    await askAgent({ projectId: 'p1', question: '지표 정의', conversationId: null }, following),
  ).toEqual(question);
  await waitUntil(() => expect(following.ended).toHaveBeenCalledOnce());
  await resumeAgent('p1', question, following);
  expect(requests.filter((r) => r.url.endsWith('/turns'))).toHaveLength(1);
  expect(
    requests
      .slice(1)
      .every(
        (r) =>
          r.body.action === 'agent_run' && r.body.turn_id === 'turn-1' && !('question' in r.body),
      ),
  ).toBe(true);
  expect(following.changed).toHaveBeenCalledTimes(2);
});

test('cancel targets the whole durable turn', async () => {
  const fetch = vi.fn(async () =>
    Response.json({ turn: { ...turn, cancel_requested: true }, question }),
  );
  vi.stubGlobal('fetch', fetch);
  await agentTurns.cancel('p1', 'turn-1');
  expect(fetch).toHaveBeenCalledWith(
    '/api/projects/p1/chat/turns/turn-1/cancel',
    expect.objectContaining({ method: 'POST' }),
  );
});

test('an agent turn records the current screen language', async () => {
  const { default: i18n } = await import('../i18n');
  const sent: Record<string, unknown>[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init: RequestInit) => {
      sent.push(JSON.parse(String(init.body)));
      return url.endsWith('/turns')
        ? Response.json({ turn, question })
        : new Response('data: {"type":"done"}\n\n', {
            headers: { 'content-type': 'text/event-stream' },
          });
    }),
  );
  try {
    await i18n.changeLanguage('ja');
    const ended = vi.fn();
    await askAgent(
      { projectId: 'p', question: '한국어로 입력한 질문', conversationId: null },
      { changed: vi.fn(), ended },
    );
    await waitUntil(() => expect(ended).toHaveBeenCalledOnce());
    expect(sent[0]).toMatchObject({ response_language: 'ja', question: '한국어로 입력한 질문' });
  } finally {
    await i18n.changeLanguage('ko');
  }
});

test('a reviewed group uses one POST with exact snapshots and the first reply as compatibility anchor', async () => {
  const posts: { url: string; body: Record<string, unknown> }[] = [];
  const batch = ['first', 'second'].map((id, index) => ({
    question_id: id,
    knowledge_version: 12,
    clarification: {
      kind: 'choice' as const,
      term: 'purchase type',
      question: `Choose ${id}`,
      options: [{ label: 'Supplies', description: '', meaning: '', refers: [] }],
    },
    scope_selection: null,
    reply:
      index === 0
        ? { option: 0, remember: false }
        : { text: 'Only approved purchases', remember: false },
  }));
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init: RequestInit) => {
      posts.push({ url, body: JSON.parse(String(init.body)) });
      return url.endsWith('/turns')
        ? Response.json({ turn, question })
        : new Response('data: {"type":"done"}\n\n', {
            headers: { 'content-type': 'text/event-stream' },
          });
    }),
  );
  const ended = vi.fn();
  await askAgent(
    {
      projectId: 'p',
      question: 'Count purchases by team',
      conversationId: 'c1',
      replyTo: batch[0].question_id,
      reply: batch[0].reply,
      replyBatch: batch,
    },
    { changed: vi.fn(), ended },
  );
  await waitUntil(() => expect(ended).toHaveBeenCalledOnce());
  const intake = posts.filter((post) => post.url.endsWith('/turns'));
  expect(intake).toHaveLength(1);
  expect(intake[0].body).toMatchObject({
    reply_to: 'first',
    reply: batch[0].reply,
    reply_batch: batch,
  });
  expect(posts.filter((post) => post.body.action === 'agent_run')).toHaveLength(1);
});

test('accepted reply metadata reaches the observer before its queued turn', async () => {
  const reply = {
    ...question,
    id: 'reply-intake',
    term_answer: { question_id: 'previous-choice', option: 0, text: null },
  };
  const queued = { ...turn, id: reply.id, status: 'queued' };
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) =>
      url.endsWith('/turns')
        ? Response.json({ turn: queued, question: reply })
        : new Response('data: {"type":"done"}\n\n', {
            headers: { 'content-type': 'text/event-stream' },
          }),
    ),
  );
  const events: string[] = [];
  const following = {
    accepted: () => events.push('accepted'),
    agent: () => events.push('turn'),
    changed: vi.fn(),
    ended: vi.fn(),
  };
  await askAgent(
    {
      projectId: 'receipt-project',
      question: question.question,
      conversationId: 'c1',
      replyTo: 'previous-choice',
      reply: { option: 0, remember: false },
    },
    following,
  );
  await waitUntil(() => expect(following.ended).toHaveBeenCalledOnce());
  expect(events.indexOf('accepted')).toBeLessThan(events.indexOf('turn'));
});

test('a new access epoch opens a fresh stream instead of replaying the previous scope', async () => {
  const streams: ReadableStreamDefaultController<Uint8Array>[] = [];
  const fetch = vi.fn(
    async () =>
      new Response(
        new ReadableStream<Uint8Array>({
          start: (controller) => {
            streams.push(controller);
          },
        }),
        { headers: { 'content-type': 'text/event-stream' } },
      ),
  );
  vi.stubGlobal('fetch', fetch);
  const client = new QueryClient();
  const first = {
    accessEpoch: conversationEpoch(client, 'scope-replay-test', 'c1'),
    agent: vi.fn(),
    changed: vi.fn(),
    ended: vi.fn(),
  };
  const firstDone = resumeAgent('scope-replay-test', question, first);
  await waitUntil(() => expect(streams).toHaveLength(1));
  streams[0].enqueue(
    new TextEncoder().encode(
      `data: ${JSON.stringify({ type: 'agent_turn', turn: { ...turn, draft: 'OLD PRIVATE DRAFT' } })}\n\n`,
    ),
  );
  await waitUntil(() => expect(first.agent).toHaveBeenCalledOnce());
  const epoch = revokeConversationEpoch(client, 'scope-replay-test', 'c1');
  const renewed = { accessEpoch: epoch, agent: vi.fn(), changed: vi.fn(), ended: vi.fn() };
  const renewedDone = resumeAgent('scope-replay-test', question, renewed);
  await waitUntil(() => expect(streams).toHaveLength(2));
  expect(renewed.agent).not.toHaveBeenCalled();
  const shared = { ...renewed, agent: vi.fn() };
  const sharedDone = resumeAgent('scope-replay-test', question, shared);
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(shared.agent).not.toHaveBeenCalled();
  streams[1].enqueue(
    new TextEncoder().encode(
      `data: ${JSON.stringify({ type: 'agent_turn', turn: { ...turn, draft: 'FRESH AUTHORIZED DRAFT' } })}\n\n`,
    ),
  );
  await waitUntil(() => expect(renewed.agent).toHaveBeenCalledOnce());
  expect(shared.agent).toHaveBeenCalledWith(
    expect.objectContaining({ draft: 'FRESH AUTHORIZED DRAFT' }),
  );
  const signedInAgain = {
    accessEpoch: conversationEpoch(new QueryClient(), 'scope-replay-test', 'c1'),
    agent: vi.fn(),
    changed: vi.fn(),
    ended: vi.fn(),
  };
  const newClientDone = resumeAgent('scope-replay-test', question, signedInAgain);
  await waitUntil(() => expect(streams).toHaveLength(3));
  expect(signedInAgain.agent).not.toHaveBeenCalled();
  for (const stream of streams) {
    stream.enqueue(new TextEncoder().encode('data: {"type":"done"}\n\n'));
    stream.close();
  }
  await Promise.all([firstDone, renewedDone, sharedDone, newClientDone]);
});

test('returning to a live response counts time since the last progress event only once', async () => {
  let feed!: ReadableStreamDefaultController<Uint8Array>;
  const fetch = vi.fn(
    async () =>
      new Response(
        new ReadableStream<Uint8Array>({
          start(c) {
            feed = c;
          },
        }),
        { headers: { 'content-type': 'text/event-stream' } },
      ),
  );
  vi.stubGlobal('fetch', fetch);
  const clock = vi.spyOn(Date, 'now').mockReturnValue(125000);
  const viewer = () => ({ live: vi.fn(), changed: vi.fn(), ended: vi.fn() });
  const first = viewer();
  const done = resumeAgent('clock', question, first);
  const push = (e: unknown) =>
    feed.enqueue(new TextEncoder().encode('data: ' + JSON.stringify(e) + '\n\n'));
  try {
    await waitUntil(() => expect(fetch).toHaveBeenCalledOnce());
    const step = {
      type: 'progress',
      turn_id: question.id,
      step: 'read',
      sequence: 1,
      elapsed_ms: 1500,
      turn_elapsed_ms: 10500,
      finished: false,
      finished_at: null,
      history: [],
    };
    push(step);
    await waitUntil(() => expect(first.live).toHaveBeenCalled());
    const replay = (ms: number) => {
      clock.mockReturnValue(ms);
      const next = viewer();
      void resumeAgent('clock', question, next);
      return next.live.mock.calls[0][0];
    };
    expect(replay(155000)).toMatchObject({ elapsed_ms: 31500, turn_elapsed_ms: 40500 });
    expect(replay(157000)).toMatchObject({ elapsed_ms: 33500, turn_elapsed_ms: 42500 });
    expect(replay(120000)).toMatchObject(step);
    expect(first.live.mock.calls[0][0]).toMatchObject(step);
    const finished = {
      ...step,
      sequence: 2,
      elapsed_ms: 35000,
      turn_elapsed_ms: 44000,
      finished: true,
      finished_at: '2026-01-01T00:00:00Z',
    };
    push(finished);
    await waitUntil(() =>
      expect(first.live).toHaveBeenCalledWith(expect.objectContaining({ finished: true })),
    );
    expect(replay(190000)).toMatchObject(finished);
    expect(fetch).toHaveBeenCalledOnce();
  } finally {
    clock.mockRestore();
    push({ type: 'done' });
    feed.close();
    await done;
  }
});
