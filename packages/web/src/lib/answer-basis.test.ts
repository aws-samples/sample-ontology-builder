import { answerBasis } from './answer-basis';
import type { KnowledgeSnapshot, MetricKnowledge } from './knowledge';
import type { Answer } from './questions';

const metric = (id: string, label: string, over: Partial<MetricKnowledge> = {}) =>
  ({
    id,
    label,
    table: 'db.orders',
    aggregation: 'sum',
    target_column: 'amount',
    ...over,
  }) as MetricKnowledge;

test('a measure that is a ratio names the metric it is divided by', () => {
  const snapshot = {
    tables: [],
    joins: [],
    metrics: [
      metric('db.orders.amount_per_buyer', '구매자당 금액', { divide_by: 'db.orders.buyers' }),
      metric('db.orders.buyers', '구매자 수', { aggregation: 'count_distinct' }),
      metric('db.orders.amount', '금액'),
    ],
  } as unknown as KnowledgeSnapshot;
  const answer = {
    sql: '',
    spec: {
      measures: [
        // The metric divides by itself; the question divides another.
        { label: '구매자당 금액', metric: 'db.orders.amount_per_buyer', divide_by: null },
        { label: '금액 비율', metric: 'db.orders.amount', divide_by: 'db.orders.buyers' },
        { label: '금액', metric: 'db.orders.amount', divide_by: null },
      ],
      dimensions: [],
      period: null,
      reason: '',
    },
  } as unknown as Answer;
  expect(answerBasis(answer, snapshot).measures.map((m) => m.denominator)).toEqual([
    '구매자 수',
    '구매자 수',
    undefined,
  ]);
});
