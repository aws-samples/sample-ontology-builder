import { expect, test } from 'vitest';
import type { AgentTurn } from '../../lib/agentChat';
import type { Question } from '../../lib/questions';
import { acknowledgedChoices } from './acknowledged-choices';

const q = (id: string, fields: Partial<Question> = {}): Question => ({
  id,
  conversation_id: 'conversation',
  question: `Saved question ${id}`,
  asked_at: '2026-11-01T00:00:00Z',
  finished_at: null,
  status: 'needs_clarification',
  answer: null,
  error: '',
  term_answer: null,
  knowledge_added: null,
  ...fields,
});
const replyTo = (id: string): Question['term_answer'] => ({
  question_id: id,
  option: 0,
  text: null,
});
const turn = (id: string, status: AgentTurn['status'] = 'completed'): AgentTurn => ({
  id,
  conversation_id: 'conversation',
  status,
  cancel_requested: false,
  created_at: '2026-11-01T00:00:01Z',
  finished_at: null,
  model_id: 'model',
  calls: [],
  question_ids: [],
  model_calls: 1,
  input_tokens: 0,
  output_tokens: 0,
  model_usd: null,
  withheld: '',
});

test.each([
  'running',
  'answered',
  'split',
  'needs_clarification',
  'failed',
  'cancelled',
  'not_answerable',
] as const)('a durable %s data child acknowledges only its original pending choice', (status) => {
  const answer = Object.freeze({ message: 'Saved choice wording' }) as NonNullable<
    Question['answer']
  >;
  const original = Object.freeze(q('original', { answer }));
  const other = Object.freeze(q('other'));
  const child = Object.freeze(
    q('child', { status, agent_turn_id: 'reply-wrapper', term_answer: replyTo(original.id) }),
  );
  const questions = [original, other, child];
  const shown = acknowledgedChoices(questions, [turn('reply-wrapper')]);
  expect(shown).not.toBe(questions);
  expect(shown[0]).toEqual({ ...original, status: 'clarified' });
  expect(shown[0].answer).toBe(answer);
  expect(shown[1]).toBe(other);
  expect(shown[2]).toBe(child);
  expect(original.status).toBe('needs_clarification');
});

test.each(['running', 'completed', 'failed', 'cancelled'] as const)(
  'an agent reply wrapper alone is not acceptance proof when %s',
  (status) => {
    const original = q('original');
    const wrapper = q('wrapper', {
      status: status === 'completed' ? 'chat' : status,
      term_answer: replyTo(original.id),
    });
    const questions = [original, wrapper];
    expect(acknowledgedChoices(questions, [turn(wrapper.id, status)])).toBe(questions);
  },
);

test('a completed document-only wrapper does not acknowledge a pending data choice', () => {
  const original = q('original');
  const wrapper = q('document-reply', { status: 'chat', term_answer: replyTo(original.id) });
  const documentTurn = {
    ...turn(wrapper.id),
    published_sections: [
      {
        id: 'section',
        index: 0,
        text: 'Saved source answer',
        kinds: ['source' as const],
        references: [{ id: 'document', kind: 'source' as const, document_id: 'document' }],
      },
    ],
  };
  const questions = [original, wrapper];
  expect(acknowledgedChoices(questions, [documentTurn])).toBe(questions);
});

test('owned child markers identify a wrapper before its turn metadata arrives', () => {
  const original = q('original');
  const wrapper = q('wrapper', { status: 'answered', term_answer: replyTo(original.id) });
  const child = q('child', { status: 'answered', agent_turn_id: wrapper.id });
  const questions = [original, wrapper, child];
  expect(acknowledgedChoices(questions, [])).toBe(questions);
});

test('legacy result IDs identify an orchestration wrapper without consuming unrelated choices', () => {
  const original = q('original');
  const wrapper = q('wrapper', {
    status: 'chat',
    parts: ['child'],
    term_answer: replyTo(original.id),
  });
  const child = q('child', { status: 'answered' });
  const questions = [original, wrapper, child];
  expect(acknowledgedChoices(questions, [])).toBe(questions);
});

test('a data split and its parented children remain valid acceptance evidence', () => {
  const original = q('original');
  const split = q('split', { status: 'split', parts: ['part'], term_answer: replyTo(original.id) });
  const part = q('part', { status: 'running', parent_id: split.id });
  expect(acknowledgedChoices([original, split, part], [])[0].status).toBe('clarified');
});

test('a legacy answered data continuation can acknowledge without an agent marker', () => {
  const original = q('original');
  const child = q('child', { status: 'answered', term_answer: replyTo(original.id) });
  expect(acknowledgedChoices([original, child], [])[0].status).toBe('clarified');
});

test.each(['chat', 'running', 'failed', 'needs_clarification'] as const)(
  'an ambiguous unmarked %s continuation is not enough to lock a choice',
  (status) => {
    const original = q('original');
    const possibleWrapper = q('possible-wrapper', { status, term_answer: replyTo(original.id) });
    const questions = [original, possibleWrapper];
    expect(acknowledgedChoices(questions, [])).toBe(questions);
  },
);

test('a continuation in another conversation cannot acknowledge the same question ID', () => {
  const original = q('original');
  const child = q('child', {
    conversation_id: 'other-conversation',
    status: 'answered',
    agent_turn_id: 'wrapper',
    term_answer: replyTo(original.id),
  });
  const questions = [original, child];
  expect(acknowledgedChoices(questions, [])).toBe(questions);
});

test('wrapper IDs in another conversation do not hide valid local child evidence', () => {
  const original = q('original');
  const child = q('child', { status: 'answered', term_answer: replyTo(original.id) });
  const otherTurn = { ...turn(child.id), conversation_id: 'other-conversation' };
  expect(acknowledgedChoices([original, child], [otherTurn])[0].status).toBe('clarified');
});

test('canonical clarified rows preserve the input list and every object', () => {
  const original = q('original', { status: 'clarified' });
  const child = q('child', { status: 'answered', term_answer: replyTo(original.id) });
  const questions = [original, child];
  expect(acknowledgedChoices(questions, [])).toBe(questions);
});

test('withheld evidence and protected originals do not produce view acknowledgements', () => {
  const original = q('original');
  const hiddenChild = q('child', {
    status: 'answered',
    agent_turn_id: 'wrapper',
    term_answer: replyTo(original.id),
    withheld: 'source.access',
  });
  const questions = [original, hiddenChild];
  expect(acknowledgedChoices(questions, [])).toBe(questions);
  const visibleChild = { ...hiddenChild, withheld: '' };
  for (const protection of [{ withheld: 'source.access' }, { cancel_requested: true }]) {
    const protectedRows = [{ ...original, ...protection }, visibleChild];
    expect(acknowledgedChoices(protectedRows, [])).toBe(protectedRows);
  }
});

test('self references and missing continuations preserve the original list', () => {
  const original = q('original', { term_answer: replyTo('original'), agent_turn_id: 'wrapper' });
  const questions = [original];
  expect(acknowledgedChoices(questions, [])).toBe(questions);
  const empty: Question[] = [];
  expect(acknowledgedChoices(empty, [])).toBe(empty);
});
