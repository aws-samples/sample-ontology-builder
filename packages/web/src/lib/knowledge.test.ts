import {
  metricDifferences,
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
