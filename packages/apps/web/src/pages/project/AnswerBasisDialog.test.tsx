import { cleanup, render } from '@testing-library/react';
import { afterEach, expect, test } from 'vitest';
import { showcaseQuestions, showcaseSnapshot } from '../../../e2e/showcase';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { Question } from '../../lib/questions';
import { AnswerBasisDialog } from './AnswerBasisDialog';

// What a reader sees in an answer's basis never names the SQL's own aliases (m0, d0, b0):
// 2026-10-03, a ratio card on the deployed app was titled "m0: 무엇을 무엇으로 나눴나".
const ALIAS = /\b[mdb]\d+\b/;

afterEach(cleanup);

const side = (over: object) => ({
  aggregation: 'sum',
  column: 'shop.orders.amount',
  column_label: '금액',
  tables: [{ id: 'shop.orders', label: '주문' }],
  rows_from: { id: 'shop.orders', label: '주문' },
  condition: '',
  sql: '',
  ...over,
});

/** The stored shapes of a ratio: with its place among the answer's columns, and before. */
const ratioAnswer = (ratio: object) =>
  ({
    id: 'q-ratio',
    question: '고객당 매출',
    status: 'answered',
    answer: {
      question: '고객당 매출',
      status: 'answered',
      engine: 'queryspec',
      spec: null,
      sql: 'SELECT t0.channel AS "d0", SUM(t0.amount) / COUNT(DISTINCT t0.customer) AS "m0"',
      columns: ['채널', '고객당 매출'],
      rows: [['web', '12.5']],
      notes: [],
      scanned_bytes: 1024,
      knowledge_version: 3,
      read: {
        knowledge_version: 3,
        tables: [{ id: 'shop.orders', label: '주문' }],
        joins: [],
        joins_complete: true,
        rules: [],
        periods: [],
        filters: [],
        ratios: [ratio],
      },
    },
  }) as unknown as Question;

const fixtures: [string, Question][] = [
  ...showcaseQuestions.map((q) => [q.id, q as unknown as Question] as [string, Question]),
  [
    'ratio with its place',
    ratioAnswer({
      column: 'm0',
      position: 1,
      numerator: side({}),
      denominator: side({ aggregation: 'count_distinct', column: 'shop.orders.customer' }),
    }),
  ],
  [
    'ratio recorded before places were kept',
    ratioAnswer({
      column: 'm0',
      numerator: side({}),
      denominator: side({ aggregation: 'count_distinct', column: 'shop.orders.customer' }),
    }),
  ],
];

test.each(fixtures)('the basis of %s names no SQL alias to its reader', (_, question) => {
  render(
    <AnswerBasisDialog
      question={question}
      snapshot={showcaseSnapshot as unknown as KnowledgeSnapshot}
      onClose={() => {}}
      onOpenGraph={() => {}}
    />,
  );
  const said = [
    ...document.body.querySelectorAll('.basis-card strong, .basis-card small, .basis-lane h4'),
  ].map((e) => e.textContent ?? '');
  expect(said.length).toBeGreaterThan(0);
  expect(said.filter((text) => ALIAS.test(text))).toEqual([]);
});
