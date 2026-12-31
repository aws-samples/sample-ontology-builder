import { describe, expect, test } from 'vitest';
import type { AgentTurn } from '../../lib/agentChat';
import type { LiveTurn } from '../../lib/agentProgress';
import type { Answer, Question } from '../../lib/questions';
import type { Exchange } from './agent-thread';
import {
  detailedResults,
  drawnResult,
  placeState,
  resultOrder,
  severalResults,
  shownResults,
  stillToCome,
} from './report-results';
import { inQuestionOrder } from './request-results';

type ReadyResult = LiveTurn['ready'][number];

const answer: Answer = {
  question: '',
  status: 'answered',
  engine: 'direct',
  spec: null,
  sql: 'SELECT 1',
  columns: ['지역', '건수'],
  column_types: ['varchar', 'bigint'],
  rows: [['서울', '3']],
  notes: [],
  message: '',
  clarification: null,
  knowledge_version: 1,
  elapsed_ms: {},
  scanned_bytes: 0,
};
const asked: Question = {
  id: 'turn',
  conversation_id: 'c',
  question: '지역별로 알려 주세요',
  asked_at: '2026-01-01T00:00:00Z',
  finished_at: null,
  status: 'running',
  error: '',
  term_answer: null,
  knowledge_added: null,
  answer: null,
};
const result = (id: string, change: Partial<Question> = {}): Question => ({
  ...asked,
  id,
  agent_turn_id: 'turn',
  question: id,
  status: 'answered',
  revision: 2,
  answer: { ...answer, question: id },
  ...change,
});
const turn: AgentTurn = {
  id: 'turn',
  conversation_id: 'c',
  created_at: asked.asked_at,
  finished_at: null,
  status: 'running',
  cancel_requested: false,
  model_id: 'm',
  calls: [],
  question_ids: ['a', 'b', 'c'],
  model_calls: 1,
  input_tokens: 0,
  output_tokens: 0,
  model_usd: 0,
  withheld: '',
};
const ready = (question: Question, index: number, of = 3) =>
  ({
    turn_id: 'turn',
    part_id: question.id,
    call_id: 'call',
    index,
    of,
    ready_at: '2026-01-01T00:00:02Z',
    elapsed_ms: 1,
    question,
  }) as unknown as ReadyResult;
const live = (events: ReadyResult[], step?: string) =>
  ({
    ready: events,
    progress: step ? { step, history: [{ step }] } : undefined,
  }) as unknown as LiveTurn;
const running = (change: Partial<Exchange> = {}): Exchange => ({
  question: asked,
  turn,
  results: ['a', 'b', 'c'].map((id) =>
    result(id, { status: 'running', answer: null, revision: 1 }),
  ),
  ...change,
});
const ids = (list: Question[]) => list.map(({ id }) => id);

describe('the results a reader may see', () => {
  test('while the turn works, those it has settled for good, in the order they were asked', () => {
    const [last, first] = [ready(result('c'), 2), ready(result('a'), 0)];
    expect(ids(shownResults(running(), live([last])).listed)).toEqual(['c']);
    const now = shownResults(running(), live([last, first]));
    expect(ids(now.listed)).toEqual(['a', 'c']);
    expect(now.order).toEqual(['a', 'b', 'c']);
  });

  test('once it has settled, each of them as it became', () => {
    const results = [result('a'), result('b', { status: 'failed', answer: null }), result('c')];
    const done = running({
      question: { ...asked, status: 'chat', answer: { ...answer, status: 'chat' } },
      turn: { ...turn, status: 'completed' },
      results,
    });
    expect(ids(shownResults(done, undefined).listed)).toEqual(['a', 'b', 'c']);
    expect(results.filter(drawnResult).map(({ id }) => id)).toEqual(['a', 'c']);
  });

  test.each([
    ['the turn', { turn: { ...turn, withheld: 'access.narrowed' } }],
    ['the question', { question: { ...asked, withheld: 'access.narrowed' } }],
    ['a stop', { turn: { ...turn, cancel_requested: true, status: 'cancelled' as const } }],
  ])('none that was only told of, once %s takes them back', (_, change) => {
    const { listed } = shownResults(running(change), live([ready(result('a'), 0)]));
    expect(listed.filter(drawnResult)).toEqual([]);
  });

  test('nor any stored result of an answer that is not the reader’s any more', () => {
    const results = [result('a'), result('b')];
    for (const change of [
      { question: { ...asked, status: 'chat' as const, withheld: 'access.narrowed' } },
      { turn: { ...turn, status: 'completed' as const, withheld: 'access.narrowed' } },
    ])
      expect(shownResults(running({ results, ...change }), undefined).listed).toEqual([]);
  });

  test('not what was told, but what is stored, once that is newer', () => {
    const told = live([ready(result('a'), 0)]);
    for (const change of [
      { withheld: 'access.tables', answer: null },
      { status: 'cancelled' as const, answer: null, cancel_requested: true },
      { status: 'running' as const, answer: null },
    ]) {
      const results = [result('a', { ...change, revision: 3 })];
      expect(shownResults(running({ results }), told).listed.filter(drawnResult)).toEqual([]);
    }
  });

  test('only what is certified while its request goes on elsewhere, and what asks back', () => {
    const results = [
      result('a'),
      result('b', { status: 'needs_clarification' }),
      result('c', { status: 'failed', answer: null }),
    ];
    const waiting = running({ turn: { ...turn, status: 'waiting' }, results });
    expect(ids(shownResults(waiting, undefined, true).listed)).toEqual(['b']);
    expect(ids(shownResults(waiting, undefined).listed)).toEqual(['a', 'b', 'c']);
  });
});

test.each([
  ['withheld', { withheld: 'access.tables' }],
  ['being stopped', { cancel_requested: true }],
  ['waiting for a choice', { status: 'needs_clarification' as const }],
  ['empty', { answer: { ...answer, rows: [] } }],
  ['refused', { answer: { ...answer, refusal: { code: 'review.unresolved_empty' } } }],
  ['doubted', { answer: { ...answer, rows: [['서울']] } }],
])('a result %s has no figures of its own in the report', (_, change) => {
  expect(drawnResult(result('a'))).toBe(true);
  expect(drawnResult(result('a', change as Partial<Question>))).toBe(false);
});

describe('the place of a result that is still to come', () => {
  const waiting = (exchange: Exchange, told?: LiveTurn, held = true) =>
    ids(shownResults(exchange, told, held).waiting);

  test('from when the question is taken apart until its result is settled for good', () => {
    expect(waiting(running())).toEqual(['a', 'b', 'c']);
    // Told as settled before its own record is read again, it is a result already.
    expect(waiting(running(), live([ready(result('b'), 1)]))).toEqual(['a', 'c']);
    const all = ['a', 'b', 'c'].map((id, i) => ready(result(id), i));
    expect(waiting(running(), live(all))).toEqual([]);
  });

  test('also of one that ended before the turn has settled what becomes of it', () => {
    const results = [
      result('a'),
      result('b', { status: 'failed', answer: null }),
      result('c', { status: 'running', answer: null }),
    ];
    expect(waiting(running({ results }), live([ready(result('a'), 0)]))).toEqual(['b', 'c']);
    // Once the turn has, each is shown as it became.
    const done = running({
      question: { ...asked, status: 'chat', answer: { ...answer, status: 'chat' } },
      turn: { ...turn, status: 'completed' },
      results: results.slice(0, 2),
    });
    expect(waiting(done, undefined, false)).toEqual([]);
    expect(ids(shownResults(done, undefined).listed)).toEqual(['a', 'b']);
  });

  test('never of one taken back, of one that asks its reader, or of a single calculation', () => {
    const results = [
      result('a', { withheld: 'access.tables', answer: null }),
      result('b', { status: 'cancelled', answer: null, cancel_requested: true }),
      result('c', { status: 'clarified', answer: null }),
      result('d', { status: 'running', answer: null }),
    ];
    expect(waiting(running({ results }))).toEqual(['d']);
    expect(waiting(running({ results: [results[3]] }))).toEqual([]);
    for (const change of [
      { turn: { ...turn, withheld: 'access.narrowed' } },
      { question: { ...asked, withheld: 'access.narrowed' } },
      { turn: { ...turn, cancel_requested: true, status: 'cancelled' as const } },
      // What its request is still held for is in another exchange, or it goes on from one: what
      // that had is numbered with it once all of it is in.
      { turn: { ...turn, status: 'waiting' as const } },
      { question: { ...asked, term_answer: { question_id: 'before', option: 0, text: null } } },
    ])
      expect(waiting(running(change))).toEqual([]);
  });

  test('it says how far the calculation is, and of another way only once the first did not answer', () => {
    const runs = (change: Partial<Question>) =>
      placeState(result('a', { status: 'running', answer: null, ...change }));
    expect(runs({})).toBe('calculating');
    expect(runs({ stage: 'queryspec', step: 'query', tried: [] })).toBe('calculating');
    expect(runs({ stage: 'direct', step: '', tried: ['queryspec'] })).toBe('another');
    expect(runs({ stage: 'queryspec', step: 'review' })).toBe('checking');
    expect(runs({ stage: 'direct', step: 'evidence', tried: ['queryspec'] })).toBe('checking');
    for (const status of ['answered', 'failed', 'not_answerable'] as const)
      expect(runs({ status })).toBe('checking');
  });
});

test('only what can be relied on is read side by side on the desk', () => {
  const doubted = result('b', {
    answer: { ...answer, refusal: { code: 'review.unresolved_empty' } },
  });
  const gone = result('c', { answer: null, withheld: 'access.tables' });
  expect(ids(detailedResults([result('a'), doubted, gone, result('d')]))).toEqual(['a', 'd']);
});

test('a result the page has not read yet goes where the turn lists it', () => {
  const stored = [result('a'), result('d')];
  const listed = { ...turn, question_ids: ['a', 'b', 'c', 'd'] };
  expect(resultOrder(stored, listed, [result('c')])).toEqual(['a', 'c', 'd']);
  expect(resultOrder(stored, listed, [result('c'), result('b')])).toEqual(['a', 'b', 'c', 'd']);
  expect(resultOrder([], listed, [result('c'), result('b')])).toEqual(['b', 'c']);
  // One no list knows of comes last.
  expect(resultOrder(stored, listed, [result('x')])).toEqual(['a', 'd', 'x']);
});

test('an answer is known to have several results as soon as anything says so', () => {
  const alone = { ...turn, question_ids: ['a'] };
  const one = running({ turn: alone, results: [result('a')] });
  expect(severalResults(one)).toBe(false);
  expect(severalResults(one, live([ready(result('a'), 0, 1)]))).toBe(false);
  expect(severalResults(one, live([ready(result('a'), 0, 3)]))).toBe(true);
  expect(severalResults({ ...one, turn })).toBe(true);
  expect(severalResults({ ...one, results: [result('a'), result('b')] })).toBe(true);
});

describe('what is still to come', () => {
  const all = ['a', 'b', 'c'].map((id, i) => ready(result(id), i));
  const stored = ['a', 'b', 'c'].map((id) => result(id));
  const coming = (exchange: Exchange, told?: LiveTurn) =>
    stillToCome(exchange, told, shownResults(exchange, told).shown);
  test('others, then their words, then what the turn has not named, then nothing', () => {
    expect(coming(running(), live(all.slice(0, 1)))).toBe('more');
    expect(coming(running(), live(all.slice(0, 2)))).toBe('more');
    expect(coming(running({ results: stored }), live(all, 'reviewing_results'))).toBe('writing');
    expect(coming(running({ results: stored }), live(all, 'composing'))).toBe('writing');
    expect(coming(running({ results: stored }), live(all, 'reading_data'))).toBe('checking');
    const plans = [{ question_id: 'd' }] as unknown as AgentTurn['current_plans'];
    expect(
      coming(
        running({ results: stored, turn: { ...turn, current_plans: plans } }),
        live(all, 'composing'),
      ),
    ).toBe('more');
    expect(
      coming(
        running({
          question: { ...asked, status: 'chat' },
          turn: { ...turn, status: 'completed' },
          results: stored,
        }),
        live(all, 'composing'),
      ),
    ).toBeNull();
  });
  test('nothing once it was stopped, failed or waits for its reader; one asked again is', () => {
    for (const change of [
      { turn: { ...turn, status: 'cancelled' as const } },
      { turn: { ...turn, cancel_requested: true } },
      { turn: { ...turn, status: 'failed' as const } },
      { turn: { ...turn, status: 'waiting' as const } },
      { question: { ...asked, cancel_requested: true } },
    ])
      expect(coming(running({ results: stored.slice(0, 1), ...change }), live(all))).toBeNull();
    const again = [result('a'), result('b', { status: 'running', answer: null })];
    expect(
      coming(
        running({
          question: { ...asked, status: 'chat' },
          turn: { ...turn, status: 'completed' },
          results: again,
        }),
      ),
    ).toBe('more');
  });
});

test('results stand in the order of their turn, whichever was stored first', () => {
  const exchange = running({ results: [result('c'), result('a'), result('b')] });
  const questions = [asked, ...exchange.results];
  expect(ids(inQuestionOrder(exchange, questions).results)).toEqual(['a', 'b', 'c']);
  const alone = running({ results: [result('c')] });
  expect(inQuestionOrder(alone, questions)).toBe(alone);
});
