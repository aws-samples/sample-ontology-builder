import { describe, expect, test } from 'vitest';
import type { AgentTurn } from '../../lib/agentChat';
import type { Question } from '../../lib/questions';
import {
  createConversationProgressIndex,
  conversationProgress,
  requestInProgress,
} from './conversation-progress';

const at = (minute: number) => `2026-11-01T00:${String(minute).padStart(2, '0')}:00Z`;
const answer = { message: 'A saved response.' } as NonNullable<Question['answer']>;
const q = (id: string, fields: Partial<Question> = {}): Question => ({
  id,
  conversation_id: 'conversation',
  question: `Question ${id}`,
  asked_at: at(0),
  finished_at: null,
  status: 'running',
  answer: null,
  error: '',
  term_answer: null,
  knowledge_added: null,
  ...fields,
});
const turn = (id: string, fields: Partial<AgentTurn> = {}): AgentTurn => ({
  id,
  conversation_id: 'conversation',
  status: 'completed',
  cancel_requested: false,
  created_at: at(0),
  finished_at: at(1),
  model_id: 'model',
  calls: [],
  question_ids: [],
  model_calls: 1,
  input_tokens: 1,
  output_tokens: 1,
  model_usd: null,
  withheld: '',
  ...fields,
});
const replyTo = (id: string): Question['term_answer'] => ({
  question_id: id,
  option: 0,
  text: null,
});
const ids = (items: Question[] | undefined) => items?.map((item) => item.id);

function threeTurns() {
  const questions = [
    q('request', { status: 'chat', parts: ['selection'], answer }),
    q('selection', { status: 'clarified', agent_turn_id: 'request', answer }),
    q('selected', {
      status: 'chat',
      asked_at: at(2),
      term_answer: replyTo('selection'),
      parts: ['split'],
      answer,
    }),
    q('split', {
      status: 'split',
      agent_turn_id: 'selected',
      term_answer: replyTo('selection'),
      parts: ['one', 'two', 'three', 'four', 'five'],
    }),
    ...['one', 'two', 'three', 'four', 'five'].map((id) =>
      q(id, {
        status: id === 'one' ? 'clarified' : 'needs_clarification',
        agent_turn_id: 'selected',
        parent_id: 'split',
        answer,
      }),
    ),
    q('followup', {
      status: 'chat',
      asked_at: at(4),
      term_answer: replyTo('one'),
      parts: ['one-result'],
      answer,
    }),
    q('one-result', {
      status: 'answered',
      agent_turn_id: 'followup',
      term_answer: replyTo('one'),
      answer,
    }),
  ];
  const turns = [
    turn('request', { question_ids: ['selection'] }),
    turn('selected', {
      created_at: at(2),
      question_ids: ['split', 'one', 'two', 'three', 'four', 'five'],
    }),
    turn('followup', { created_at: at(4), question_ids: ['one-result'] }),
  ];
  return { questions, turns };
}

test('three linked turns count one result and four choices without their clarified parents', () => {
  const { questions, turns } = threeTurns();
  const progress = conversationProgress(questions, turns)!;
  expect(ids(progress.answered)).toEqual(['one-result']);
  expect(ids(progress.pending)).toEqual(['two', 'three', 'four', 'five']);
  expect(progress.running).toEqual([]);
  expect(progress.preparing).toBe(false);
  expect(progress.failed).toEqual([]);
});

test('ownership links work before agent turn metadata arrives', () => {
  const { questions } = threeTurns();
  const progress = conversationProgress(questions, [])!;
  expect(ids(progress.answered)).toEqual(['one-result']);
  expect(ids(progress.pending)).toEqual(['two', 'three', 'four', 'five']);
});

test('a later unrelated request wins even when an older child finishes or arrives last', () => {
  const { questions, turns } = threeTurns();
  const later = q('unrelated', { asked_at: at(10) });
  const oldChild = q('late-child', {
    asked_at: at(20),
    finished_at: at(30),
    agent_turn_id: 'selected',
    status: 'answered',
    answer,
  });
  expect(ids(conversationProgress([...questions, later, oldChild], turns)?.running)).toEqual([
    'unrelated',
  ]);
  expect(conversationProgress([...questions, later, oldChild], turns)?.answered).toEqual([]);
});

test('a later reply belongs to its original request even after another request', () => {
  const { questions, turns } = threeTurns();
  const unrelated = q('unrelated', { asked_at: at(3) });
  const progress = conversationProgress([...questions, unrelated], turns)!;
  expect(ids(progress.answered)).toEqual(['one-result']);
  expect(progress.pending).toHaveLength(4);
});

test('equal ids and explicit references never merge different conversations', () => {
  const { questions, turns } = threeTurns();
  const other = q('followup', {
    conversation_id: 'other',
    asked_at: at(10),
    term_answer: replyTo('one'),
    status: 'answered',
    answer,
  });
  const progress = conversationProgress([...questions, other], turns)!;
  expect(progress.answered).toEqual([other]);
  expect(progress.pending).toEqual([]);
});

test('missing parents retain independently readable results', () => {
  const child = q('orphan', {
    agent_turn_id: 'missing-turn',
    parent_id: 'missing-split',
    status: 'answered',
    answer,
  });
  expect(conversationProgress([child], [])?.answered).toEqual([child]);
});

test('an active wrapper prepares until its running child is visible', () => {
  const root = q('root', { parts: ['child'] });
  const active = turn('root', { status: 'running', question_ids: ['child'] });
  expect(conversationProgress([root], [active])).toMatchObject({ preparing: true, running: [] });
  const child = q('child', { agent_turn_id: 'root' });
  expect(conversationProgress([root, child], [active])).toMatchObject({
    preparing: false,
    running: [child],
  });
});

test('accepted input with an active continuation is preparing, not a completed answer', () => {
  const old = q('choice', { status: 'clarified', answer });
  const next = q('next', { asked_at: at(2), term_answer: replyTo(old.id) });
  const progress = conversationProgress(
    [old, next],
    [turn('next', { status: 'queued', created_at: at(2) })],
  )!;
  expect(progress.preparing).toBe(true);
  expect(progress.answered).toEqual([]);
  expect(progress.pending).toEqual([]);
});

test('failed continuation dispatch leaves an unaccepted choice actionable', () => {
  const old = q('choice', { status: 'needs_clarification', answer });
  const next = q('next', { status: 'failed', asked_at: at(2), term_answer: replyTo(old.id) });
  const progress = conversationProgress(
    [old, next],
    [turn('next', { status: 'failed', created_at: at(2) })],
  )!;
  expect(progress.pending).toEqual([old]);
  expect(progress.preparing).toBe(false);
});

test('a real continuation result wins while the old choice projection is still pending', () => {
  const old = q('choice', { status: 'needs_clarification', answer });
  const next = q('next', {
    status: 'chat',
    asked_at: at(2),
    term_answer: replyTo(old.id),
    parts: ['result'],
  });
  const result = q('result', {
    agent_turn_id: 'next',
    term_answer: replyTo(old.id),
    status: 'answered',
    answer,
  });
  const progress = conversationProgress(
    [old, next, result],
    [turn('next', { question_ids: ['result'] })],
  )!;
  expect(progress.answered).toEqual([result]);
  expect(progress.pending).toEqual([]);
});

test('nested splits count their current leaves, never the split and clarification containers', () => {
  const root = q('root', { status: 'chat', parts: ['choice'] });
  const choice = q('choice', { status: 'clarified', agent_turn_id: 'root', answer });
  const split = q('split', {
    status: 'split',
    term_answer: replyTo('choice'),
    parts: ['east', 'west'],
  });
  const east = q('east', { status: 'answered', parent_id: 'split', answer });
  const west = q('west', { status: 'needs_clarification', parent_id: 'split', answer });
  const progress = conversationProgress([root, choice, split, east, west], [])!;
  expect(progress.answered).toEqual([east]);
  expect(progress.pending).toEqual([west]);
  expect(progress.preparing).toBe(false);
});

describe('withheld parents never expose cached descendants', () => {
  test.each(['question-withheld', 'turn-withheld'] as const)('%s', (kind) => {
    const root = q('root', {
      status: 'chat',
      parts: ['done', 'choice'],
      question: 'PRIVATE root',
      answer,
    });
    const parent = turn('root', { question_ids: ['done', 'choice'] });
    if (kind === 'question-withheld') root.withheld = 'source.access';
    if (kind === 'turn-withheld') parent.withheld = 'access.narrowed';
    const children = [
      q('done', { status: 'answered', answer, question: 'PRIVATE result' }),
      q('choice', { status: 'needs_clarification', answer, question: 'PRIVATE choice' }),
    ];
    const progress = conversationProgress([root, ...children], [parent])!;
    expect(progress.answered).toEqual([]);
    expect(progress.pending).toEqual([]);
    const hidden = progress.unavailable;
    expect(ids(hidden)).toEqual(['done', 'choice']);
    expect(
      hidden.every((item) => item.question === '' && item.answer === null && item.error === ''),
    ).toBe(true);
    expect(JSON.stringify(progress)).not.toContain('PRIVATE');
    expect(progress.preparing).toBe(false);
  });
});

test('a protected original also protects its continuation in a later turn', () => {
  const { questions, turns } = threeTurns();
  questions.find((item) => item.id === 'one')!.withheld = 'source.access';
  const progress = conversationProgress(questions, turns)!;
  expect(progress.answered).toEqual([]);
  expect(ids(progress.unavailable)).toEqual(['one-result']);
  expect(progress.pending).toHaveLength(4);
});

test('a merely failed parent does not hide independent completed children', () => {
  const root = q('root', { status: 'failed', parts: ['child'] });
  const child = q('child', { status: 'answered', answer });
  expect(
    conversationProgress([root, child], [turn('root', { status: 'failed' })])?.answered,
  ).toEqual([child]);
});

test('terminal result categories stay distinct and refusal is not a success', () => {
  const root = q('root', { status: 'chat', parts: ['failed', 'refused', 'cancelled', 'withheld'] });
  const children = [
    q('failed', { status: 'failed' }),
    q('refused', { status: 'not_answerable', answer }),
    q('cancelled', { status: 'cancelled', answer }),
    q('withheld', { status: 'answered', answer, withheld: 'source.access' }),
  ];
  const progress = conversationProgress([root, ...children], [])!;
  expect(ids(progress.failed)).toEqual(['failed', 'refused']);
  expect(ids(progress.cancelled)).toEqual(['cancelled']);
  expect(ids(progress.unavailable)).toEqual(['withheld']);
  expect(progress.answered).toEqual([]);
});

test('empty, completed wrappers and unresolved containers do not manufacture progress', () => {
  expect(conversationProgress([], [])).toBeUndefined();
  expect(
    conversationProgress([q('root', { status: 'chat', answer })], [turn('root')]),
  ).toBeUndefined();
  expect(
    conversationProgress([q('split', { status: 'split', parts: ['missing'] })], []),
  ).toBeUndefined();
});

test('ownership cycles terminate without leaking a protected row', () => {
  const a = q('a', { parent_id: 'b', withheld: 'source.access' });
  const b = q('b', { parent_id: 'a' });
  expect(conversationProgress([a, b], [])).toBeUndefined();
});

test('a cancelled parent keeps its answered child and the separately cancelled child', () => {
  const root = q('root', { status: 'cancelled', parts: ['east', 'west'] });
  const east = q('east', { status: 'answered', parent_id: 'root', answer });
  const west = q('west', { status: 'cancelled', parent_id: 'root' });
  const progress = conversationProgress(
    [root, east, west],
    [turn('root', { status: 'cancelled' })],
  )!;
  expect(progress.answered).toEqual([east]);
  expect(ids(progress.cancelled)).toEqual(['west']);
  expect(progress.preparing).toBe(false);
});

test('parent cancellation stops only still-running owned children', () => {
  const root = q('root', {
    status: 'chat',
    cancel_requested: true,
    parts: ['done', 'choice', 'running'],
  });
  const done = q('done', { status: 'answered', answer });
  const choice = q('choice', { status: 'needs_clarification', answer });
  const running = q('running');
  const progress = conversationProgress([root, done, choice, running], [])!;
  expect(progress.answered).toEqual([done]);
  expect(progress.pending).toEqual([choice]);
  expect(ids(progress.cancelled)).toEqual(['running']);
  expect(progress.running).toEqual([]);
});

test('a cancelled original never cancels its successful follow-up retry', () => {
  const original = q('original', { status: 'cancelled' });
  const retry = q('retry', {
    status: 'chat',
    asked_at: at(2),
    term_answer: replyTo('original'),
    parts: ['result'],
  });
  const result = q('result', {
    status: 'answered',
    agent_turn_id: 'retry',
    term_answer: replyTo('original'),
    answer,
  });
  const progress = conversationProgress(
    [original, retry, result],
    [turn('retry', { created_at: at(2), question_ids: ['result'] })],
  )!;
  expect(progress.answered).toEqual([result]);
  expect(progress.cancelled).toEqual([]);
  expect(progress.preparing).toBe(false);
});

test('a row with its own cancellation request cannot show its stale answer', () => {
  const result = q('result', { status: 'answered', cancel_requested: true, answer });
  const progress = conversationProgress([result], [])!;
  expect(progress.answered).toEqual([]);
  expect(ids(progress.cancelled)).toEqual(['result']);
  expect(progress.cancelled[0].answer).toBeNull();
});

test('waiting wrappers still prepare while admission is being retried', () => {
  const root = q('root');
  const progress = conversationProgress([root], [turn('root', { status: 'waiting' })])!;
  expect(progress.preparing).toBe(true);
  expect(progress.running).toEqual([]);
});

test('five linked leaves distinguish four empty results from an unconfirmed returned answer', () => {
  const { questions, turns } = threeTurns();
  const empty = {
    ...answer,
    status: 'answered' as const,
    engine: 'queryspec' as const,
    sql: 'SELECT id FROM service_records',
    rows: [],
    fallthrough: [],
    notes: [{ code: 'service.elsewhere_empty', params: {}, text: 'No matching service rows.' }],
  };
  const doubtful = {
    ...empty,
    sql: 'SELECT id FROM upload_records',
    fallthrough: [
      {
        engine: 'queryspec' as const,
        kind: 'doubted' as const,
        reason: 'Starting from uploads can omit registry records with no upload.',
        sql: 'SELECT id FROM upload_records',
      },
      {
        engine: 'direct' as const,
        kind: 'empty' as const,
        reason: 'The alternative query also returned no rows.',
        sql: 'SELECT id FROM registry_records',
      },
    ],
  };
  const completed = questions.map((question) =>
    question.id === 'one-result'
      ? { ...question, answer: doubtful }
      : ['two', 'three', 'four', 'five'].includes(question.id)
        ? { ...question, status: 'answered' as const, answer: empty }
        : question,
  );
  const progress = conversationProgress(completed, turns)!;
  expect(progress.answered).toEqual([]);
  expect(ids(progress.empty)).toEqual(['two', 'three', 'four', 'five']);
  expect(ids(progress.unconfirmed)).toEqual(['one-result']);
  expect(progress.pending).toEqual([]);
  expect(progress.running).toEqual([]);
  expect(progress.failed).toEqual([]);
  expect(progress.preparing).toBe(false);
});

test('a scalar zero is an answered result rather than an empty result set', () => {
  const result = q('zero', { status: 'answered', answer: { ...answer, rows: [['0']] } });
  const progress = conversationProgress([result], [])!;
  expect(progress.answered).toEqual([result]);
  expect(progress.empty).toEqual([]);
  expect(progress.unconfirmed).toEqual([]);
});

test('a successful later engine is not unconfirmed because an earlier engine was doubted', () => {
  const result = q('recovered', {
    status: 'answered',
    answer: {
      ...answer,
      engine: 'direct',
      sql: 'SELECT id FROM registry_records',
      rows: [['record-1']],
      fallthrough: [
        {
          engine: 'queryspec',
          kind: 'doubted',
          reason: 'An earlier query omitted records.',
          sql: 'SELECT id FROM upload_records',
        },
      ],
    },
  });
  const progress = conversationProgress([result], [])!;
  expect(progress.answered).toEqual([result]);
  expect(progress.empty).toEqual([]);
  expect(progress.unconfirmed).toEqual([]);
});

test('an unresolved empty review is unconfirmed while an ordinary refusal stays failed', () => {
  const root = q('root', { status: 'chat', parts: ['unconfirmed', 'refused'] });
  const unconfirmed = q('unconfirmed', {
    status: 'not_answerable',
    answer: {
      ...answer,
      rows: [],
      refusal: { code: 'review.unresolved_empty', params: {} },
    },
  });
  const refused = q('refused', {
    status: 'not_answerable',
    answer: { ...answer, rows: [], refusal: { code: 'query.unsupported', params: {} } },
  });
  const progress = conversationProgress([root, unconfirmed, refused], [])!;
  expect(progress.unconfirmed).toEqual([unconfirmed]);
  expect(progress.failed).toEqual([refused]);
  expect(progress.answered).toEqual([]);
  expect(progress.empty).toEqual([]);
});

test('legacy results without row metadata and standalone chat remain answered', () => {
  const legacy = q('legacy', { status: 'answered', answer });
  expect(conversationProgress([legacy], [])?.answered).toEqual([legacy]);
  const chat = q('chat', { status: 'chat', answer: { ...answer, rows: [] } });
  expect(conversationProgress([chat], [])?.answered).toEqual([chat]);
});

test('protected empty and unconfirmed results cannot enter the new public categories', () => {
  const root = q('root', {
    status: 'chat',
    parts: ['empty', 'unconfirmed'],
    withheld: 'access.narrowed',
  });
  const empty = q('empty', { status: 'answered', answer: { ...answer, rows: [] } });
  const unconfirmed = q('unconfirmed', {
    status: 'not_answerable',
    answer: {
      ...answer,
      rows: [],
      refusal: { code: 'review.unresolved_empty', params: {} },
    },
  });
  const progress = conversationProgress([root, empty, unconfirmed], [])!;
  expect(ids(progress.unavailable)).toEqual(['empty', 'unconfirmed']);
  expect(progress.empty).toEqual([]);
  expect(progress.unconfirmed).toEqual([]);
  expect(progress.answered).toEqual([]);
  expect(progress.unavailable.every((question) => question.answer === null)).toBe(true);
});

test('the result barrier covers every turn and missing row in the current request only', () => {
  const { questions, turns } = threeTurns();
  const old = q('old-result', {
    status: 'answered',
    answer,
    asked_at: '2026-10-31T00:00:00Z',
  });
  turns[2].question_ids.push('not-fetched-yet');
  const progress = conversationProgress([old, ...questions], turns)!;
  expect(new Set(progress.requestIds)).toEqual(
    new Set([...questions.map((question) => question.id), 'not-fetched-yet']),
  );
  expect(progress.requestIds).not.toContain(old.id);
  expect(progress.requestIds?.every((id) => !id.includes('\0'))).toBe(true);
  expect(requestInProgress(progress)).toBe(true);
});

test('turn-only roots and missing parents retain their raw identities', () => {
  const result = q('result', {
    parent_id: 'missing-parent',
    agent_turn_id: 'turn-only',
    status: 'answered',
    answer,
  });
  const progress = conversationProgress(
    [result],
    [turn('turn-only', { question_ids: [result.id] })],
  )!;
  expect(new Set(progress.requestIds)).toEqual(new Set(['result', 'missing-parent', 'turn-only']));
  expect(requestInProgress(progress)).toBe(false);
});

test('a completed parent holds sibling results until every declared child arrives', () => {
  const root = q('root', { status: 'chat', parts: ['done', 'late'], answer });
  const done = q('done', { status: 'answered', answer, parent_id: 'root' });
  const parent = turn('root', { question_ids: ['done', 'late'] });
  const partial = conversationProgress([root, done], [parent])!;
  expect(partial.answered).toEqual([done]);
  expect(partial.preparing).toBe(true);
  expect(requestInProgress(partial)).toBe(true);
  const late = q('late', { status: 'answered', answer, parent_id: 'root' });
  const complete = conversationProgress([root, done, late], [parent])!;
  expect(complete.answered).toEqual([done, late]);
  expect(complete.preparing).toBe(false);
  expect(requestInProgress(complete)).toBe(false);
});

test('a completed turn waits for its declared first result even before any result arrives', () => {
  const parent = turn('root', { question_ids: ['late'] });
  expect(conversationProgress([], [parent])).toMatchObject({
    answered: [],
    running: [],
    preparing: true,
  });
});

test('a split with a missing declared child holds its completed sibling', () => {
  const split = q('split', { status: 'split', parts: ['done', 'late'] });
  const done = q('done', { status: 'answered', answer, parent_id: 'split' });
  const progress = conversationProgress([split, done], [])!;
  expect(progress.preparing).toBe(true);
  expect(requestInProgress(progress)).toBe(true);
});

test.each(['failed', 'cancelled', 'withheld'] as const)(
  'a %s ancestor does not wait forever for an absent descendant',
  (terminal) => {
    const root = q('root', {
      status: terminal === 'withheld' ? 'chat' : terminal,
      parts: ['split', 'done'],
      ...(terminal === 'withheld' ? { withheld: 'access.unavailable' } : {}),
    });
    const split = q('split', {
      status: 'split',
      parent_id: 'root',
      parts: ['absent'],
    });
    const done = q('done', { status: 'answered', answer, parent_id: 'root' });
    const progress = conversationProgress([root, split, done], [])!;
    expect(progress.preparing).toBe(false);
    expect(requestInProgress(progress)).toBe(false);
    expect(progress.answered).toEqual(terminal === 'withheld' ? [] : [done]);
  },
);

test('failure in one branch does not release results while another child is missing', () => {
  const root = q('root', { status: 'chat', parts: ['failed', 'done', 'late'] });
  const failed = q('failed', { status: 'failed', parent_id: 'root' });
  const done = q('done', { status: 'answered', parent_id: 'root', answer });
  const progress = conversationProgress([root, failed, done], [])!;
  expect(progress.failed).toEqual([failed]);
  expect(progress.preparing).toBe(true);
  expect(requestInProgress(progress)).toBe(true);
});

test('the result barrier releases on terminal outcomes and holds choices or running work', () => {
  expect(requestInProgress(undefined)).toBe(false);
  for (const status of ['answered', 'failed', 'cancelled', 'not_answerable'] as const) {
    expect(requestInProgress(conversationProgress([q('result', { status, answer })], []))).toBe(
      false,
    );
  }
  for (const status of ['needs_clarification', 'running'] as const) {
    expect(requestInProgress(conversationProgress([q('result', { status, answer })], []))).toBe(
      true,
    );
  }
});

test('a completed turn waits for its running public question before releasing results', () => {
  const root = q('root', { status: 'running', parts: ['done'] });
  const done = q('done', { status: 'answered', answer, parent_id: root.id });
  const completed = turn(root.id, { question_ids: [done.id] });
  expect(conversationProgress([root, done], [completed])?.preparing).toBe(true);
  expect(conversationProgress([{ ...root, status: 'chat' }, done], [completed])?.preparing).toBe(
    false,
  );
});

describe('a progress index belongs to one immutable snapshot', () => {
  test('cached family state preserves each anchor traversal and unrelated requests', () => {
    const root = q('root', { status: 'chat', parts: ['child'], answer });
    const child = q('child', { status: 'answered', parent_id: 'root', answer });
    const other = q('other', { asked_at: at(20) });
    const index = createConversationProgressIndex([root, child, other], []);
    expect(index.familyKey(root)).toBe(index.familyKey(child));
    expect(index.familyKey(root)).not.toBe(index.familyKey(other));
    expect(index.read(root)?.requestIds).toEqual(['root', 'child']);
    expect(index.read(child)?.requestIds).toEqual(['child', 'root']);
    expect(index.read()?.requestIds).toEqual(['other']);
    expect(index.read(root)?.requestIds).toEqual(['root', 'child']);
    expect(index.read(root)?.answered).toEqual([child]);
    expect(index.familyKey({ id: 'absent', conversation_id: 'conversation' })).toBeUndefined();
  });

  test('new withholding cannot reuse readable state from the previous snapshot', () => {
    const root = q('root', { status: 'chat', parts: ['child'], answer });
    const child = q('child', { status: 'answered', parent_id: 'root', answer });
    const original = createConversationProgressIndex([root, child], []);
    expect(original.read(child)?.answered).toEqual([child]);
    const changed = createConversationProgressIndex(
      [{ ...root, withheld: 'access.narrowed' }, child],
      [],
    );
    expect(changed.read(child)?.answered).toEqual([]);
    expect(changed.read(child)?.unavailable).toMatchObject([
      { id: child.id, question: '', answer: null },
    ]);
    expect(original.read(child)?.answered).toEqual([child]);
  });

  test('later child arrival settles only the new snapshot', () => {
    const root = q('root', { status: 'chat', parts: ['one', 'late'], answer });
    const one = q('one', { status: 'answered', parent_id: root.id, answer });
    const pending = createConversationProgressIndex([root, one], []);
    expect(pending.read(root)?.preparing).toBe(true);
    const late = q('late', { status: 'answered', parent_id: root.id, answer });
    const complete = createConversationProgressIndex([root, one, late], []);
    expect(complete.read(root)?.preparing).toBe(false);
    expect(complete.read(root)?.answered).toEqual([one, late]);
    expect(pending.read(root)?.preparing).toBe(true);
  });

  test('protection traverses ownership cycles without leaking their terminal child', () => {
    const one = q('one', { status: 'chat', parent_id: 'two', withheld: 'access.narrowed' });
    const two = q('two', { status: 'chat', parent_id: 'one', parts: ['leaf'] });
    const leaf = q('leaf', { parent_id: 'two', status: 'answered', answer });
    const index = createConversationProgressIndex([one, two, leaf], []);
    expect(index.familyKey(one)).toBe(index.familyKey(leaf));
    expect(index.read(leaf)?.answered).toEqual([]);
    expect(index.read(leaf)?.unavailable).toMatchObject([
      { id: leaf.id, question: '', answer: null },
    ]);
  });
});

test('a turn failed to start is not in progress, even before its question reads failed', () => {
  // The server ended it past its claim window (job.start_failed). A question projection
  // read just before that end still says running; the turn's end is what counts.
  const asked = q('asked');
  const queued = turn('asked', { status: 'queued', finished_at: null });
  expect(conversationProgress([asked], [queued])).toMatchObject({ preparing: true });
  const ended = turn('asked', { status: 'failed', finished_at: at(2) });
  for (const question of [asked, q('asked', { status: 'failed', error: 'job.start_failed' })]) {
    const progress = conversationProgress([question], [ended]);
    expect(progress?.preparing ?? false).toBe(false);
    expect(progress?.running ?? []).toEqual([]);
  }
});
