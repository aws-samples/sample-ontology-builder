import { expect, test } from 'vitest';
import { sending, type Question } from './questions';
import { mergeQuestionSnapshot, newestQuestion } from './question-cache';

const running = { ...sending('A saved question', 'conversation'), id: 'question' };
const done: Question = {
  ...running,
  status: 'answered',
  answer: {
    question: running.question,
    status: 'answered',
    spec: null,
    sql: 'SELECT 1',
    columns: ['value'],
    rows: [['1']],
    notes: [],
    message: '',
    clarification: null,
    knowledge_version: 1,
    elapsed_ms: {},
    scanned_bytes: 0,
  },
};

test('an earlier list cannot erase an admitted continuation or rewind a finished result', () => {
  const admitted = {
    ...running,
    id: 'reply',
    term_answer: { question_id: done.id, option: 0, text: null },
  };
  expect(mergeQuestionSnapshot([running], [done, admitted], (q) => q.id === admitted.id)).toEqual([
    done,
    admitted,
  ]);
  expect(mergeQuestionSnapshot([], [done, admitted], (q) => q.id === admitted.id)).toEqual([
    admitted,
  ]);
});

test('access narrowing is applied even when its snapshot has an older execution status', () => {
  const hidden = { ...running, withheld: 'access.narrowed', answer: null };
  expect(newestQuestion(hidden, done)).toBe(hidden);
});

test('the server may roll back an optimistic stop or return the answer that finished first', () => {
  const stopped: Question = { ...running, status: 'cancelled', cancel_requested: true };
  expect(newestQuestion(running, stopped)).toBe(running);
  expect(newestQuestion(done, stopped)).toBe(done);
  expect(newestQuestion(stopped, done)).toBe(stopped);
});

test('an acknowledged choice stays acknowledged unless the offered question changes', () => {
  const pending: Question = {
    ...done,
    status: 'needs_clarification',
    answer: {
      ...done.answer!,
      status: 'needs_clarification',
      clarification: { kind: 'choice', term: 'scope', question: 'Which scope?', options: [] },
    },
  };
  const acknowledged: Question = { ...pending, status: 'clarified' };
  expect(newestQuestion(pending, acknowledged)).toBe(acknowledged);
  const changed: Question = {
    ...pending,
    answer: { ...pending.answer!, knowledge_version: 2 },
  };
  expect(newestQuestion(changed, acknowledged)).toBe(changed);
});

test('metadata updates and another conversation are not discarded as stale execution', () => {
  const updated = { ...done, verified_id: 'verified' };
  expect(newestQuestion(updated, done)).toBe(updated);
  const other = { ...running, conversation_id: 'other' };
  expect(newestQuestion(other, done)).toBe(other);
});

test('a newly redacted row overrides a newer execution status without restoring its prose', () => {
  const redacted = {
    ...running,
    projection_scope: 'scope-a',
    answer: { ...done.answer!, message: '', notes: [] },
  };
  expect(newestQuestion(redacted, done)).toBe(redacted);
  const complete = { ...redacted, status: 'answered' as const };
  expect(newestQuestion(redacted, complete)).toBe(complete);
  const furtherRestricted = { ...redacted, projection_scope: 'scope-b' };
  expect(newestQuestion(furtherRestricted, complete)).toBe(furtherRestricted);
});

test('a fresh unmarked completed row can restore fields after a redacted projection', () => {
  const redacted = { ...done, projection_scope: 'scope-a' };
  const restored = { ...done, answer: { ...done.answer!, message: 'Fresh authorized prose' } };
  expect(newestQuestion(restored, redacted)).toBe(restored);
});

test('empty and absent projection markers preserve ordinary execution monotonicity', () => {
  expect(newestQuestion({ ...running, projection_scope: '', withheld: '' }, done)).toBe(done);
  const empty = { ...done, projection_scope: '', withheld: '' };
  expect(newestQuestion(running, empty)).toBe(empty);
});

test('a settled question runs again only where it was written since', () => {
  const settled = { ...done, revision: 4 };
  expect(newestQuestion({ ...running, revision: 5 }, settled).status).toBe('running');
  for (const revision of [4, 3, undefined])
    expect(newestQuestion({ ...running, revision }, settled)).toBe(settled);
});

test('an old preview cannot restore a newer running snapshot that removed it', () => {
  const cleared = { ...running, revision: 5, calculation_preview: null };
  const preview = {
    ...running,
    revision: 4,
    calculation_preview: {
      id: 'old-run',
      revision: 4,
      created_at: '',
      expires_at: '',
      answer: done.answer!,
    },
  };
  expect(newestQuestion(preview, cleared)).toBe(cleared);
  expect(newestQuestion(cleared, preview)).toBe(cleared);
  const withheld = { ...preview, withheld: 'access.narrowed' };
  expect(newestQuestion(withheld, cleared)).toBe(withheld);
});
