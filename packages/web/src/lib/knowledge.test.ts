import {
  describeChange,
  describeMetric,
  metricDifferences,
  type KnowledgeSnapshot,
  tableTitle,
  type MetricKnowledge,
  type TableKnowledge,
} from './knowledge';

const titled = (label: string) => tableTitle({ name: 'raw_name', label } as TableKnowledge);

test('a label that runs into a description is cut to its name', () => {
  expect(titled('game_02 공통캐릭터마스터 - 캐릭터 생성일, 레벨 등')).toBe('game_02 공통캐릭터마스터');
  expect(titled('공통환불내역 테이블로, 결제 취소를 담는다')).toBe('공통환불내역');
  expect(titled('매출 트랜잭션')).toBe('매출 트랜잭션');
  expect(titled('')).toBe('raw_name');
});

test('a proposal shows the parts it changes, even when the one-line definition reads the same', () => {
  const table = {
    columns: [
      { name: 'refund_dtm', label: '환불일시' },
      { name: 'base_dt', label: '기준일자' },
    ],
  } as TableKnowledge;
  const now = {
    aggregation: 'count_distinct',
    target_column: 'txn_id',
    filters: [{ column: 'refund_dtm', op: '>', value: '0' }],
    time_column: 'refund_dtm',
  } as MetricKnowledge;
  const proposed = { ...now, filters: [], time_column: 'base_dt' } as MetricKnowledge;
  expect(metricDifferences(now, proposed, table)).toEqual([
    { what: '조건', now: '환불일시(refund_dtm) > 0', proposed: '없음' },
    { what: '시간 기준', now: '환불일시(refund_dtm)', proposed: '기준일자(base_dt)' },
  ]);
});

test('a proposal of another label alone shows the label', () => {
  const now = {
    label: '활성 유저 수',
    aggregation: 'count_distinct',
    target_column: 'user_id',
    filters: [],
    time_column: 'day',
  } as unknown as MetricKnowledge;
  const proposed = { ...now, label: '활성 유저 수 (누적)' } as MetricKnowledge;
  expect(metricDifferences(now, proposed, undefined)).toEqual([
    { what: '이름', now: '활성 유저 수', proposed: '활성 유저 수 (누적)' },
  ]);
});

// A ratio metric: a sum over one table divided by a count metric of another.
const shop = {
  id: 'db.orders',
  columns: [{ name: 'amount', label: '금액' }],
} as TableKnowledge;
const counted = (id: string, label: string) =>
  ({
    id,
    label,
    aggregation: 'count_distinct',
    target_column: 'member_id',
    filters: [],
  }) as unknown as MetricKnowledge;
const perMember = {
  id: 'db.orders.amount_per_member',
  label: '회원당 금액',
  table: 'db.orders',
  aggregation: 'sum',
  target_column: 'amount',
  filters: [],
  time_column: null,
  divide_by: 'db.members.buyers',
} as unknown as MetricKnowledge;
const ratioMetrics = [
  perMember,
  counted('db.members.buyers', '구매 회원 수'),
  counted('db.members.visitors', '방문 회원 수'),
];

test('a ratio metric is explained with its denominator, not as its numerator alone', () => {
  expect(describeMetric(perMember, shop, ratioMetrics)).toBe('금액 합계 ÷ 구매 회원 수');
  // Without the other metrics at hand the denominator is still named, by its id.
  expect(describeMetric(perMember, shop)).toBe('금액 합계 ÷ buyers');
});

test('a proposal that changes only the denominator shows that difference', () => {
  const proposed = { ...perMember, divide_by: 'db.members.visitors' };
  expect(metricDifferences(perMember, proposed, shop, ratioMetrics)).toEqual([
    { what: '분모', now: '구매 회원 수', proposed: '방문 회원 수' },
  ]);
  expect(
    metricDifferences(perMember, { ...perMember, divide_by: null }, shop, ratioMetrics),
  ).toEqual([{ what: '분모', now: '구매 회원 수', proposed: '없음' }]);
});

test('a change to the denominator says so in the review', () => {
  const snapshot = { tables: [shop], metrics: ratioMetrics } as unknown as KnowledgeSnapshot;
  expect(
    describeChange(
      { kind: 'metric.update', metric: perMember.id, divide_by: 'db.members.visitors' },
      snapshot,
    ),
  ).toBe('지표 회원당 금액: 분모 → 방문 회원 수');
  expect(
    describeChange(
      { kind: 'metric.update', metric: perMember.id, clear_divide_by: true },
      snapshot,
    ),
  ).toBe('지표 회원당 금액: 분모 없앰');
});
