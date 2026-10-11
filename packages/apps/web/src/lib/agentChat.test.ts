import { afterEach, expect, test, vi } from 'vitest';
import { agentChat, agentTurns, askAgent, resumeAgent, setAgentChat } from './agentChat';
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
