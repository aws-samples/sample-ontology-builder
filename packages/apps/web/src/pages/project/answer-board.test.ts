import { expect, test } from 'vitest';
import type { Answer } from '../../lib/questions';
import { boardValues } from './answer-board';

const answer = {
  columns: ['분류', '수치'],
  rows: [
    ['001', '10'],
    ['002', '20'],
  ],
  column_types: ['varchar', 'integer'],
  notes: [],
  spec: {
    measures: [{ metric: null, label: '수치' }],
    dimensions: [{ label: '분류', table: 't', column: 'c' }],
  },
} as unknown as Answer;

test('grouped values use one scale across all pages and preserve the original row identities', () => {
  const data = boardValues({ ...answer, rows: [...answer.rows, ['003', '100']] });
  expect(data.comparable).toBe(true);
  expect(data.max).toBe(100);
  expect(data.values[0]).toMatchObject({ label: '001', row: 0, number: 10 });
});

test('numeric identifiers in record results never become quantitative towers', () => {
  const data = boardValues({ ...answer, spec: null, column_types: ['int', 'int'] });
  expect(data.comparable).toBe(false);
  expect(data.values.every((value) => value.number === null)).toBe(true);
  expect(data.values[0].value).toBe('001');
});

test('unrelated measures do not share a visual scale just because their values are numbers', () => {
  const data = boardValues({
    ...answer,
    rows: [['100', '3000']],
    columns: ['사람 수', '금액'],
    column_types: ['int', 'decimal'],
    spec: {
      ...answer.spec!,
      dimensions: [],
      measures: [
        { metric: null, aggregation: 'count', label: '사람 수', divide_by: null },
        { metric: null, aggregation: 'sum', label: '금액', divide_by: null },
      ],
    },
  });
  expect(data.single).toBe(true);
  expect(data.comparable).toBe(false);
  expect(data.values.map((value) => value.column)).toEqual([0, 1]);
});

test('a time series uses real date distances, keeps missing values, and sorts without changing row identity', () => {
  const data = boardValues({
    ...answer,
    columns: ['날짜', '수치'],
    rows: [
      ['2026-07-10', '3'],
      ['2026-07-01', '8'],
      ['2026-07-03', null],
    ],
    spec: {
      ...answer.spec!,
      dimensions: [{ table: 't', column: 'd', label: '날짜', time_grain: 'day' }],
    },
  });
  expect(data.timeline).toBe(true);
  expect(data.values.map((value) => value.row)).toEqual([1, 2, 0]);
  expect(data.values[1].number).toBeNull();
  expect(data.values[2].time! - data.values[0].time!).toBe(9 * 86400000);
});

test('missing-period zero results are not drawn as zero activity', () => {
  const data = boardValues({
    ...answer,
    rows: [['0', '0']],
    notes: [{ code: 'period.no_data', params: {}, text: '' }],
  });
  expect(data.unavailable).toBe(true);
  expect(data.values).toEqual([]);
});

test('negative values remain exact without a misleading positive-height encoding', () => {
  const data = boardValues({
    ...answer,
    rows: [
      ['A', '-12'],
      ['B', '6'],
    ],
  });
  expect(data.comparable).toBe(false);
  expect(data.values[0].number).toBe(-12);
  expect(data.values[0].exact).toContain('-12');
});
