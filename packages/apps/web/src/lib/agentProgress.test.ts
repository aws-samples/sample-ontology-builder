import { afterEach, expect, test, vi } from 'vitest';
import { resumeAgent, setAgentChat } from './agentChat';
import {
  advanceLive,
  durationSeconds,
  stepMs,
  type LiveTurn,
  type NarrationEvent,
  type ProgressEvent,
  type ResultReadyEvent,
} from './agentProgress';
import type { Question } from './questions';

const step = (sequence: number, name: string, text: string, finished = true) => ({
  sequence,
  step: name,
  text,
  words: {},
  started_at: '2026-10-24T03:12:00Z',
  finished_at: finished ? '2026-10-24T03:12:01Z' : null,
  elapsed_ms: 1200,
});

function progressEvent(
  sequence: number,
  name: string,
  text: string,
  patch: Partial<ProgressEvent> = {},
): ProgressEvent {
  const history = Array.from({ length: sequence }, (_, i) =>
    i + 1 === sequence ? step(i + 1, name, text, false) : step(i + 1, 'understanding', '질문'),
  );
  return {
    type: 'progress',
    turn_id: 'turn',
    language: 'ko',
    turn_elapsed_ms: 4000,
    finished: false,
    first_result_ms: null,
    total_ms: null,
    ...step(sequence, name, text, false),
    history,
    ...patch,
  };
}

function readyEvent(part: string, index: number, of: number, call = 'call-a'): ResultReadyEvent {
  return {
    type: 'result_ready',
    turn_id: 'turn',
    part_id: part,
    call_id: call,
    index,
    of,
    ready_at: '2026-10-24T03:12:06Z',
    elapsed_ms: 6000,
    question: { id: part, status: 'answered' } as Question,
  };
}

const fold = (events: (ProgressEvent | ResultReadyEvent)[], start?: LiveTurn) =>
  events.reduce<LiveTurn | undefined>((live, event, i) => advanceLive(live, event, i), start)!;

test('a new step replaces the one before it; an older sequence never comes back', () => {
  const live = fold([
    progressEvent(1, 'understanding', '질문을 이해하고 있습니다'),
    progressEvent(2, 'reading_data', '데이터를 조회하고 있습니다'),
    progressEvent(1, 'understanding', '질문을 이해하고 있습니다'),
  ]);
  expect(live.progress?.text).toBe('데이터를 조회하고 있습니다');
  expect(live.progress?.sequence).toBe(2);
  // The same step with new words (a split part done) is the same line, updated.
  const counted = advanceLive(
    live,
    progressEvent(2, 'reading_data', '데이터를 조회하고 있습니다 (2개 중 1개 완료)', {
      words: { done: 1, total: 2 },
    }),
    10,
  );
  expect(counted.progress?.words).toEqual({ done: 1, total: 2 });
  expect(counted.receivedAt).toBe(10);
});

test('a finished turn stays finished', () => {
  const live = fold([
    progressEvent(3, 'composing', '답변을 작성하고 있습니다', { finished: true }),
    progressEvent(3, 'composing', '답변을 작성하고 있습니다'),
  ]);
  expect(live.progress?.finished).toBe(true);
});

test('parts are kept once in arrival order without moving earlier results', () => {
  const live = fold([
    readyEvent('a2', 1, 2),
    readyEvent('b1', 0, 1, 'call-b'),
    readyEvent('a1', 0, 2),
    readyEvent('a2', 1, 2),
  ]);
  expect(live.ready.map((part) => part.part_id)).toEqual(['a2', 'b1', 'a1']);
});

test('a reconnect replaying the current step and every settled part changes nothing shown', () => {
  const before = fold([
    progressEvent(1, 'understanding', '질문을 이해하고 있습니다'),
    readyEvent('a1', 0, 2),
    progressEvent(2, 'reading_data', '데이터를 조회하고 있습니다'),
  ]);
  const after = fold(
    [readyEvent('a1', 0, 2), progressEvent(2, 'reading_data', '데이터를 조회하고 있습니다')],
    before,
  );
  expect(after.ready).toBe(before.ready);
  expect(after.progress?.sequence).toBe(2);
  expect(after.progress?.history).toHaveLength(2);
});

test('elapsed time counts on from the client clock, and settles once a step ends', () => {
  const running = step(2, 'reading_data', '', false);
  expect(stepMs(running, 1000, 3500)).toBe(1200 + 2500);
  expect(stepMs(step(1, 'understanding', ''), 1000, 9000)).toBe(1200);
  expect(durationSeconds(1234)).toBe(1.2);
  expect(durationSeconds(12_600)).toBe(13);
});

afterEach(() => {
  vi.unstubAllGlobals();
  setAgentChat(undefined, false);
});

test('the agent stream hands progress and settled results to the screen, in order', async () => {
  const question = { id: 'turn', conversation_id: 'c', status: 'running' } as Question;
  const events = [
    progressEvent(1, 'understanding', '질문을 이해하고 있습니다'),
    readyEvent('a1', 0, 1),
    { type: 'done', question_id: 'turn' },
  ];
  vi.stubGlobal(
    'fetch',
    vi.fn(
      async () =>
        new Response(events.map((e) => `data: ${JSON.stringify(e)}\n\n`).join(''), {
          headers: { 'content-type': 'text/event-stream' },
        }),
    ),
  );
  const live = vi.fn();
  await resumeAgent('p', question, { changed: vi.fn(), ended: vi.fn(), live });
  expect(live.mock.calls.map(([event]) => event.type)).toEqual(['progress', 'result_ready']);
});

const line = (sequence: number, text: string): NarrationEvent => ({
  type: 'narration',
  turn_id: 'turn',
  sequence,
  source: 'agent',
  kind: 'preface',
  text,
  words: {},
  language: 'ko',
  at: '2026-10-24T03:12:00Z',
  final: true,
});

test('narration lines accumulate in order, a replayed line kept once', () => {
  let live = advanceLive(undefined, line(2, '기간이 없어 전체 기간으로 계산하겠습니다.'), 0);
  live = advanceLive(live, line(1, "'총 통화 수'를 보겠습니다."), 0);
  live = advanceLive(live, line(2, '기간이 없어 전체 기간으로 계산하겠습니다.'), 0);
  expect(live.narration?.map((l) => l.sequence)).toEqual([1, 2]);
  expect(live.ready).toEqual([]);
});

test('a working signal updates liveness only, including while the writer is silent', async () => {
  const question = { id: 'turn', conversation_id: 'c', status: 'running' } as Question;
  const events = [
    progressEvent(1, 'interpreting_question', 'SQL 작성'),
    { type: 'working' },
    { type: 'done', question_id: 'turn' },
  ];
  vi.stubGlobal(
    'fetch',
    vi.fn(
      async () =>
        new Response(events.map((e) => `data: ${JSON.stringify(e)}\n\n`).join(''), {
          headers: { 'content-type': 'text/event-stream' },
        }),
    ),
  );
  const updates: LiveTurn[] = [];
  await resumeAgent('p', question, {
    changed: vi.fn(),
    ended: vi.fn(),
    live: (event) =>
      updates.push(advanceLive(updates.at(-1), event, updates.length ? 16_000 : 1000)),
  });
  expect(updates).toHaveLength(2);
  expect(updates[1]).toEqual({ ...updates[0], signalAt: 16_000 });
  expect(updates[1].receivedAt).toBe(1000);
  expect(stepMs(updates[1].progress!, updates[1].receivedAt, 23_000)).toBe(23_200);
});
