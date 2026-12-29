import { afterEach, expect, test, vi } from 'vitest';
import * as agentChat from './agentChat';
import type { ProgressEvent, ResultReadyEvent } from './agentProgress';
import type { Following } from './answerStream';
import type { Question } from './questions';
import { waitUntil } from '../test-wait';

// A screen that leaves while its turn's stream lives, and comes back.
const question = {
  id: 'turn-back',
  question: '매장 수',
  conversation_id: 'c1',
  status: 'running',
  asked_at: '2026-10-25T00:00:00Z',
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
  question_ids: ['child'],
  model_calls: 1,
  input_tokens: 0,
  output_tokens: 0,
  model_usd: 0,
  revision: 3,
  withheld: '',
} as agentChat.AgentTurn;
const progress = (sequence: number): ProgressEvent => ({
  type: 'progress',
  turn_id: question.id,
  sequence,
  step: 'reading_data',
  text: `단계 ${sequence}`,
  words: {},
  language: 'ko',
  started_at: question.asked_at,
  finished_at: null,
  elapsed_ms: 10,
  turn_elapsed_ms: 10,
  finished: false,
  first_result_ms: null,
  total_ms: null,
  history: [],
});
const ready: ResultReadyEvent = {
  type: 'result_ready',
  turn_id: question.id,
  part_id: 'child',
  call_id: 'call',
  index: 0,
  of: 1,
  ready_at: question.asked_at,
  elapsed_ms: 10,
  question: { ...question, id: 'child', status: 'answered' } as Question,
};

afterEach(() => vi.unstubAllGlobals());

function observer() {
  const told: { live: string[]; agent: number; states: string[] } = {
    live: [],
    agent: 0,
    states: [],
  };
  const following: Following = {
    changed: vi.fn(),
    ended: vi.fn(),
    accepted: vi.fn(),
    agent: () => (told.agent += 1),
    connection: (_q, state) => told.states.push(state),
    live: (event) =>
      told.live.push(
        event.type === 'working'
          ? 'working'
          : event.type === 'result_ready' || event.type === 'calculation_ready'
            ? event.part_id
            : `${event.type === 'progress' ? 'p' : 'n'}${event.sequence}`,
      ),
  };
  return { following, told };
}

test('a screen back while its stream lives is told what it said, then what it says', async () => {
  let controller!: ReadableStreamDefaultController<Uint8Array>;
  const fetch = vi.fn(
    async () =>
      new Response(new ReadableStream<Uint8Array>({ start: (c) => void (controller = c) }), {
        headers: { 'content-type': 'text/event-stream' },
      }),
  );
  vi.stubGlobal('fetch', fetch);
  const send = (event: object) =>
    controller.enqueue(new TextEncoder().encode(`data: ${JSON.stringify(event)}\n\n`));
  const first = observer();
  const done = agentChat.resumeAgent('p-back', question, first.following);
  await waitUntil(() => expect(fetch).toHaveBeenCalledOnce());
  send({ type: 'agent_turn', turn });
  send(progress(1));
  send(ready);
  await waitUntil(() => expect(first.told.live).toEqual(['p1', 'child']));

  // The screen leaves and comes back: the same stream, joined, its story so far replayed.
  const back = observer();
  expect(agentChat.resumeAgent('p-back', question, back.following)).toBe(done);
  expect(fetch).toHaveBeenCalledOnce(); // no second connection, nothing asked again
  expect(back.following.accepted).toHaveBeenCalledWith(question);
  expect(back.told.states).toEqual(['live']);
  expect(back.told.agent).toBe(1);
  expect(back.told.live).toEqual(['p1', 'child']);

  send(progress(2));
  await waitUntil(() => expect(back.told.live).toEqual(['p1', 'child', 'p2']));
  send({ type: 'done', question_id: question.id });
  controller.close();
  await done;
  expect(back.following.ended).toHaveBeenCalledOnce();
  expect(back.told.states.at(-1)).toBe('closed');
});

test('a screen that left is told nothing more, and joining twice is joining once', async () => {
  let controller!: ReadableStreamDefaultController<Uint8Array>;
  vi.stubGlobal(
    'fetch',
    vi.fn(
      async () =>
        new Response(new ReadableStream<Uint8Array>({ start: (c) => void (controller = c) }), {
          headers: { 'content-type': 'text/event-stream' },
        }),
    ),
  );
  const send = (event: object) =>
    controller.enqueue(new TextEncoder().encode(`data: ${JSON.stringify(event)}\n\n`));
  const gone = observer();
  const done = agentChat.resumeAgent('p-left', question, gone.following);
  await waitUntil(() => expect(controller).toBeDefined());
  const stays = observer();
  void agentChat.resumeAgent('p-left', question, stays.following);
  void agentChat.resumeAgent('p-left', question, stays.following);
  agentChat.leaveAgent(gone.following);
  send(progress(1));
  await waitUntil(() => expect(stays.told.live).toEqual(['p1']));
  expect(gone.told.live).toEqual([]);
  send({ type: 'done', question_id: question.id });
  controller.close();
  await done;
  expect(gone.following.ended).not.toHaveBeenCalled();
  expect(stays.following.ended).toHaveBeenCalledOnce();
});
