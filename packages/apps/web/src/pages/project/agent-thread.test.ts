import { expect, test } from 'vitest';
import type { AgentTurn } from '../../lib/agentChat';
import { sending, type Question } from '../../lib/questions';
import { exchangesOf } from './agent-thread';

const parent = { ...sending('어제 표준 AU / 사업 AU 알려줘', 'c1'), id: 'turn-1' };
const child = { ...sending('어제 사업활성유저수(AU)는 얼마야?', 'c1'), id: 'query-1' };

test('a calculation stays under the original user turn even before turn metadata is fetched', () => {
  const query = { ...child, agent_turn_id: parent.id };
  const exchanges = exchangesOf([parent, query], []);
  expect(exchanges).toHaveLength(1);
  expect(exchanges[0].question.question).toBe(parent.question);
  expect(exchanges[0].results).toEqual([query]);
});

test('already saved turns group their results without rewriting old records', () => {
  const saved = { ...parent, status: 'chat' as const, parts: [child.id] };
  expect(exchangesOf([saved, child], [])[0].results).toEqual([child]);
  const turn = { id: parent.id, question_ids: [child.id] } as AgentTurn;
  expect(exchangesOf([parent, child], [turn])).toHaveLength(1);
});

test('split descendants remain in the same turn while unrelated questions keep their place', () => {
  const split = { ...child, agent_turn_id: parent.id, status: 'split' as const, parts: ['part'] };
  const part = { ...child, id: 'part', parent_id: split.id };
  const other = { ...sending('다른 질문', 'c1'), id: 'q2' };
  const exchanges = exchangesOf([parent, part, split, other], []);
  expect(exchanges.map((e) => e.question.id)).toEqual([parent.id, other.id]);
  expect(exchanges[0].results).toEqual([part]);
});

test('a missing parent never hides a readable result', () => {
  expect(exchangesOf([{ ...child, agent_turn_id: parent.id }], [])).toHaveLength(1);
});

test("the engine's clarification under an agent turn is shown once, on its own card", () => {
  const card = {
    kind: 'term' as const,
    term: '하늘별',
    question: "'하늘별'는 어떤 게임인가요?",
    options: [],
  };
  const asked = {
    ...child,
    agent_turn_id: parent.id,
    status: 'needs_clarification' as const,
    answer: { ...(child.answer ?? {}), message: '', clarification: card } as Question['answer'],
  };
  const root = {
    ...parent,
    status: 'chat' as const,
    answer: {
      ...(asked.answer as NonNullable<Question['answer']>),
      clarification: null,
      message: card.question,
    },
  };
  const [exchange] = exchangesOf([root, asked], []);
  expect(exchange.question.answer?.message).toBe('');
  expect(exchange.results).toEqual([asked]);
});
