import { measureReadings } from './answer-values';
import type { MetricKnowledge } from './knowledge';
import type { Answer, Measure } from './questions';

const counted = (id: string, over: Partial<MetricKnowledge> = {}) =>
  ({
    id,
    label: id,
    aggregation: 'count_distinct',
    target_column: 'member_id',
    ...over,
  }) as MetricKnowledge;
const metrics = [
  counted('db.members.buyers'),
  counted('db.members.visitors'),
  counted('db.orders.amount', { aggregation: 'sum', target_column: 'amount' }),
  counted('db.members.buy_rate', { divide_by: 'db.members.visitors' }),
];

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

test('a share and a rate of change read as percentages, whatever their size', () => {
  const shares = answer(
    [
      { label: '구매자', metric: 'db.members.buyers' },
      { label: '비중', derive: { op: 'share', of: 0 } },
      { label: '증감률', derive: { op: 'change_rate', of: 0 } },
    ],
    [['A', '10', '0.0457', '1.5']],
  );
  expect(measureReadings(shares, metrics)).toEqual([null, 'number', 'percent', 'percent']);
});

test('a count over a count within 0..1 is a rate; an amount over a count is a number', () => {
  const ratios = answer(
    [
      { label: '구매자', metric: 'db.members.buyers' },
      { label: '방문자', metric: 'db.members.visitors' },
      { label: '금액', metric: 'db.orders.amount' },
      { label: '구매율', derive: { op: 'ratio', of: 0, other: 1 } },
      { label: '구매자당 금액', derive: { op: 'ratio', of: 2, other: 0 } },
      { label: '구매율2', metric: 'db.members.buyers', divide_by: 'db.members.visitors' },
      { label: '구매율3', metric: 'db.members.buy_rate' },
      { label: '인당 건수', aggregation: 'count', divide_by: 'db.members.visitors' },
    ],
    [
      ['A', '5', '100', '900', '0.05', '180', '0.05', '0.05', '3.2'],
      ['B', '0', '40', '0', '0', '0', '0', '0', '1.1'],
    ],
  );
  expect(measureReadings(ratios, metrics)).toEqual([
    null,
    'number',
    'number',
    'number',
    'percent',
    'number',
    'percent',
    'percent',
    // A count over a count past 1 is a number of things per thing, not a rate.
    'number',
  ]);
});

test('without the metrics at hand a ratio of metrics reads as a number', () => {
  const ratio = answer(
    [{ label: '구매율', metric: 'db.members.buyers', divide_by: 'db.members.visitors' }],
    [['A', '0.05']],
  );
  expect(measureReadings(ratio)).toEqual([null, 'number']);
});
