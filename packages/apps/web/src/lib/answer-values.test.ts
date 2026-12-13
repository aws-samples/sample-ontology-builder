import { measureReadings } from './answer-values';
import type { KnowledgeSnapshot, MetricKnowledge } from './knowledge';
import type { Answer, Measure } from './questions';

const metric = (id: string, over: Partial<MetricKnowledge>) =>
  ({ id, label: id, filters: [], divide_by: null, ...over }) as MetricKnowledge;
const members = (column: string, over: Partial<MetricKnowledge> = {}) =>
  metric(`db.members.${column}`, {
    table: 'db.members',
    aggregation: 'count_distinct',
    target_column: 'member_id',
    ...over,
  });

// Members, their orders and their visits: a member is one concept across the three tables.
const snapshot = {
  metrics: [
    members('all'),
    members('active', { filters: [{ column: 'state', op: '=', value: 'on' }] }),
    metric('db.orders.buyers', {
      table: 'db.orders',
      aggregation: 'count_distinct',
      target_column: 'member_id',
    }),
    metric('db.orders.orders', { table: 'db.orders', aggregation: 'count', target_column: null }),
    metric('db.orders.order_ids', {
      table: 'db.orders',
      aggregation: 'count_distinct',
      target_column: 'order_id',
    }),
    metric('db.orders.amount', { table: 'db.orders', aggregation: 'sum', target_column: 'amount' }),
    metric('db.visits.visitors', {
      table: 'db.visits',
      aggregation: 'count_distinct',
      target_column: 'member_id',
    }),
    metric('db.visits.returning', {
      table: 'db.visits',
      aggregation: 'count_distinct',
      target_column: 'member_id',
      filters: [{ column: 'visit_no', op: '>', value: '1' }],
    }),
    metric('db.visits.returning_rate', {
      table: 'db.visits',
      aggregation: 'count_distinct',
      target_column: 'member_id',
      filters: [{ column: 'visit_no', op: '>', value: '1' }],
      divide_by: 'db.visits.visitors',
    }),
  ],
  concepts: [
    {
      name: 'member',
      bindings: [
        { table: 'db.members', columns: ['member_id'], identity: true },
        { table: 'db.orders', columns: ['member_id'], identity: false },
        { table: 'db.visits', columns: ['member_id'], identity: false },
      ],
    },
  ],
} as unknown as KnowledgeSnapshot;

const answer = (measures: Partial<Measure>[], rows: string[][]): Answer =>
  ({
    columns: ['구분', ...measures.map((m) => m.label!)],
    rows,
    spec: {
      measures: measures.map((m) => ({ metric: null, divide_by: null, ...m })),
      dimensions: [{ table: 'db.members', column: 'grade', label: '구분', time_grain: null }],
      period: null,
      reason: '',
    },
  }) as unknown as Answer;

const reading = (measure: Partial<Measure>, values: string[], known = snapshot) =>
  measureReadings(
    answer(
      [measure],
      values.map((v) => ['A', v]),
    ),
    known,
  )[1];

test('a share and a rate of change read as percentages, whatever their size', () => {
  const shares = answer(
    [
      { label: '구매자', metric: 'db.orders.buyers' },
      { label: '비중', derive: { op: 'share', of: 0 } },
      { label: '증감률', derive: { op: 'change_rate', of: 0 } },
    ],
    [['A', '10', '0.0457', '1.5']],
  );
  expect(measureReadings(shares, snapshot)).toEqual([null, 'number', 'percent', 'percent']);
});

test('a percent rank and a cumulative share read as percentages, a rank and a bucket as numbers', () => {
  const places = answer(
    [
      { label: '구매자', metric: 'db.orders.buyers' },
      { label: '순위', derive: { op: 'rank', of: 0, lowest: false } },
      { label: '백분위', derive: { op: 'percent_rank', of: 0, lowest: false } },
      { label: '누적', derive: { op: 'cume_dist', of: 0, lowest: false } },
      { label: '구간', derive: { op: 'ntile', of: 0, lowest: false, buckets: 4 } },
    ],
    [['A', '10', '1', '0.998', '1', '1']],
  );
  expect(measureReadings(places, snapshot)).toEqual([
    null,
    'number',
    'number',
    'percent',
    'percent',
    'number',
  ]);
});

test('a count over a count of other things is a number per thing, even when every value is below 1', () => {
  // Purchases per member: rows over subjects.
  expect(
    reading({ label: 'x', metric: 'db.orders.orders', divide_by: 'db.members.all' }, [
      '0.3',
      '0.5',
    ]),
  ).toBe('number');
  // Distinct orders over distinct members: two different subjects.
  expect(
    reading({ label: 'x', metric: 'db.orders.order_ids', divide_by: 'db.members.all' }, ['0.3']),
  ).toBe('number');
  // An amount over members.
  expect(
    reading({ label: 'x', metric: 'db.orders.amount', divide_by: 'db.members.all' }, ['0.3']),
  ).toBe('number');
});

test('the members counted among all members are a share of them', () => {
  // Buyers (members with orders) over every member: the member table holds them all.
  expect(
    reading({ label: 'x', metric: 'db.orders.buyers', divide_by: 'db.members.all' }, ['0.3']),
  ).toBe('percent');
  // Returning visitors over visitors: the same count under one more condition.
  expect(reading({ label: 'x', metric: 'db.visits.returning_rate' }, ['0.3'])).toBe('percent');
  expect(
    reading(
      {
        label: 'x',
        metric: 'db.visits.visitors',
        divide_by: 'db.visits.visitors',
        filters: [{ table: 'db.visits', column: 'visit_no', op: '>', value: '1' }],
      } as Partial<Measure>,
      ['0.3'],
    ),
  ).toBe('percent');
  // Two ad-hoc measures, the second under a condition the first does not have.
  const ratio = answer(
    [
      { label: '방문자', table: 'db.visits', column: 'member_id', aggregation: 'count_distinct' },
      {
        label: '재방문자',
        table: 'db.visits',
        column: 'member_id',
        aggregation: 'count_distinct',
        filters: [{ table: 'db.visits', column: 'visit_no', op: '>', value: '1' }],
      } as Partial<Measure>,
      { label: '재방문율', derive: { op: 'ratio', of: 1, other: 0 } },
      { label: '역비율', derive: { op: 'ratio', of: 0, other: 1 } },
    ],
    [['A', '10', '3', '0.3', '3.3']],
  );
  expect(measureReadings(ratio, snapshot)).toEqual([null, 'number', 'number', 'percent', 'number']);
});

test('a count not within the other is no share of it: the denominator narrows what the numerator does not', () => {
  // Buyers over active members: a buyer need not be active.
  expect(
    reading({ label: 'x', metric: 'db.orders.buyers', divide_by: 'db.members.active' }, ['0.3']),
  ).toBe('number');
  // Visitors over buyers: two tables, neither holding every member.
  expect(
    reading({ label: 'x', metric: 'db.visits.visitors', divide_by: 'db.orders.buyers' }, ['0.3']),
  ).toBe('number');
  // The same count over itself, no narrower.
  expect(
    reading({ label: 'x', metric: 'db.visits.visitors', divide_by: 'db.visits.visitors' }, ['1']),
  ).toBe('number');
});

test('a measure keeps its reading whatever the values of a period', () => {
  const rate = { label: 'x', metric: 'db.visits.returning_rate' };
  const perMember = { label: 'x', metric: 'db.orders.orders', divide_by: 'db.members.all' };
  expect(reading(rate, ['0.3'])).toBe(reading(rate, ['0.3', '1.2']));
  expect(reading(perMember, ['0.3'])).toBe(reading(perMember, ['0.3', '1.2']));
});

test('without the knowledge at hand a ratio of metrics reads as a number', () => {
  const ratio = answer(
    [{ label: 'x', metric: 'db.orders.buyers', divide_by: 'db.members.all' }],
    [['A', '0.3']],
  );
  expect(measureReadings(ratio)).toEqual([null, 'number']);
});

test("the server's reading of a share is kept whichever path answered", () => {
  // SQL another path wrote: no spec measures, the server said the column is a share.
  const direct = {
    columns: ['비율'],
    rows: [['0.3949']],
    column_readings: ['percent'],
  } as unknown as Answer;
  expect(measureReadings(direct, snapshot)).toEqual(['percent']);
});

test('a projected grouping key keeps its dimension role when an internal order measure is absent', () => {
  const displayed = answer([{ label: 'Items' }, { label: 'Sort by label' }], [['001', '2']]);
  displayed.columns = ['Item label', 'Items'];
  displayed.column_schema = { version: 1, columns: [{ role: 'dimension' }, { role: 'measure' }] };
  expect(measureReadings(displayed)).toEqual([null, 'number']);
});
