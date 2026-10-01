import { answerBasis, answerTables } from './answer-basis';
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

test('what an answer read is what it recorded: tables and joins by their names then, rules said or not recorded', () => {
  const read = {
    knowledge_version: 7,
    tables: [
      { id: 'db.orders', label: 'Orders' },
      { id: 'db.users', label: 'Users' },
    ],
    joins: [{ child: 'db.orders.user_id', parent: 'db.users.id', join: 'j1' }],
    joins_complete: false,
    rules: [
      {
        how: 'excluded',
        table: 'db.orders',
        table_label: 'Orders',
        column: 'test',
        column_label: 'Test',
        value: 'Y',
      },
      { how: 'hidden', table: '', table_label: '', column: '', column_label: '', value: '' },
    ],
    periods: [{ table: 'db.orders', key: 'day', start: null, end: null, how: 'period.latest' }],
    filters: [
      { table: 'db.orders', column: 'channel', column_label: 'Channel', op: '=', values: ['web'] },
    ],
  };
  const basis = answerBasis({ sql: 'SELECT 1', spec: null, read } as unknown as Answer, undefined);
  expect(basis.read).toEqual({
    tables: [
      { id: 'db.orders', label: 'Orders', lane: undefined },
      { id: 'db.users', label: 'Users', lane: undefined },
    ],
    joins: [{ from: 'Orders', to: 'Users', on: 'Orders.user_id = Users.id' }],
    joinsComplete: false,
    conditions: ['Channel = web'],
    rules: ['Orders · Test = Y', '볼 수 없는 규칙이 적용됨'],
    periods: ['Orders · 최신 파티션'],
    version: 7,
  });
  expect(answerTables({ read } as unknown as Answer)).toEqual(['db.orders', 'db.users']);
  // SQL a model wrote does not record rules; none were is not the same.
  const direct = answerBasis(
    { spec: null, read: { ...read, rules: null } } as unknown as Answer,
    undefined,
  );
  expect(direct.read!.rules).toBeNull();
  expect(answerBasis({ spec: null, read: null } as unknown as Answer, undefined).read).toBeNull();
  expect(answerTables({ read: null } as unknown as Answer)).toEqual([]);
});
