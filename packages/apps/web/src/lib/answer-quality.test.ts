import { expect, test } from 'vitest';
import type { Answer, Fallthrough } from './questions';
import { currentAnswerDoubt, outcomeOfAnswer } from './answer-quality';

function answer(fields: Partial<Answer> = {}): Answer {
  return {
    question: 'How many purchase requests are there?',
    status: 'answered',
    spec: null,
    sql: 'SELECT COUNT(*) FROM purchases',
    columns: ['Requests'],
    rows: [['2']],
    notes: [],
    message: '',
    clarification: null,
    knowledge_version: 1,
    elapsed_ms: {},
    scanned_bytes: 0,
    ...fields,
  };
}

const doubt: Fallthrough = {
  kind: 'doubted',
  engine: 'queryspec',
  reason: 'The query includes a different population.',
  sql: 'SELECT COUNT(*) FROM purchases',
};

test('a doubt for the returned engine and SQL takes priority over an empty result', () => {
  const result = answer({ rows: [], fallthrough: [doubt] });
  expect(currentAnswerDoubt(result)).toBe(doubt);
  expect(outcomeOfAnswer(result)).toBe('unconfirmed');
});

test('missing engine means the original queryspec path', () => {
  expect(currentAnswerDoubt(answer({ fallthrough: [doubt] }))).toBe(doubt);
});

test('leading and trailing SQL whitespace does not lose the current doubt', () => {
  const result = answer({ sql: `\n ${doubt.sql}  `, fallthrough: [doubt] });
  expect(currentAnswerDoubt(result)).toBe(doubt);
});

test('a previous engine failure does not taint the successful returned path', () => {
  const result = answer({ engine: 'direct', fallthrough: [doubt] });
  expect(currentAnswerDoubt(result)).toBeUndefined();
  expect(outcomeOfAnswer(result)).toBe('answered');
  const direct = { ...doubt, engine: 'direct' as const };
  expect(currentAnswerDoubt(answer({ engine: 'direct', fallthrough: [doubt, direct] }))).toBe(
    direct,
  );
});

test('a repaired query with different SQL does not inherit an earlier doubt', () => {
  const result = answer({ sql: 'SELECT COUNT(*) FROM approved_purchases', fallthrough: [doubt] });
  expect(currentAnswerDoubt(result)).toBeUndefined();
  expect(outcomeOfAnswer(result)).toBe('answered');
});

test.each([undefined, '', '  '])(
  'legacy doubt without meaningful SQL still matches (%s)',
  (sql) => {
    const legacy = { ...doubt, sql };
    expect(currentAnswerDoubt(answer({ fallthrough: [legacy] }))).toBe(legacy);
  },
);

test('legacy answer without SQL still preserves the returned engine doubt', () => {
  expect(currentAnswerDoubt(answer({ sql: undefined, fallthrough: [doubt] }))).toBe(doubt);
});

test('retry notes record history and are not a current review failure', () => {
  const result = answer({
    notes: [{ code: 'answer.retried_doubted', params: {}, text: 'An earlier result was retried.' }],
  });
  expect(currentAnswerDoubt(result)).toBeUndefined();
  expect(outcomeOfAnswer(result)).toBe('answered');
});

test('freeform messages and non-doubt path failures do not determine quality', () => {
  const result = answer({
    message: 'A previous review failed, then the query was repaired.',
    fallthrough: [{ ...doubt, kind: 'run' }],
  });
  expect(currentAnswerDoubt(result)).toBeUndefined();
  expect(outcomeOfAnswer(result)).toBe('answered');
});

test('the structured unresolved-empty refusal is unconfirmed even without a doubt record', () => {
  const result = answer({ rows: [], refusal: { code: 'review.unresolved_empty' } });
  expect(currentAnswerDoubt(result)).toBeUndefined();
  expect(outcomeOfAnswer(result)).toBe('unconfirmed');
});

test('ordinary empty rows stay distinct from an unconfirmed result', () => {
  expect(outcomeOfAnswer(answer({ rows: [] }))).toBe('empty');
  expect(outcomeOfAnswer(answer({ rows: [], engine: 'direct', fallthrough: [doubt] }))).toBe(
    'empty',
  );
});

test.each([{ rows: [['0']] }, { rows: [[null]] }, { rows: [['0', '0']] }])(
  'scalar values in $rows are rows, not an empty result',
  ({ rows }) => {
    expect(outcomeOfAnswer(answer({ rows }))).toBe('answered');
  },
);

test('missing runtime rows are safe and do not invent an empty result', () => {
  const legacy = answer();
  delete (legacy as Partial<Answer>).rows;
  expect(outcomeOfAnswer(legacy)).toBe('answered');
  expect(outcomeOfAnswer({ ...legacy, rows: null } as unknown as Answer)).toBe('answered');
});

test('classifying does not change execution status, saved values or metadata', () => {
  const result = Object.freeze(answer({ rows: [], fallthrough: [Object.freeze(doubt)] }));
  const before = JSON.stringify(result);
  expect(outcomeOfAnswer(result)).toBe('unconfirmed');
  expect(result.status).toBe('answered');
  expect(JSON.stringify(result)).toBe(before);
});
