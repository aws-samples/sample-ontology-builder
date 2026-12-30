import { expect, test } from 'vitest';
import type { Answer } from '../../lib/questions';
import { boardValues, prefersFlatView } from './answer-board';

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

test('a name added beside a code stands in its label only where most rows have one', () => {
  const named = (names: (string | null)[]) =>
    boardValues({
      ...answer,
      columns: ['고객', '고객 이름', '주문', '수치'],
      column_types: ['varchar', 'varchar', 'varchar', 'integer'],
      column_schema: {
        version: 1,
        columns: [
          { role: 'dimension' },
          { role: 'dimension_label', of: 0 },
          { role: 'dimension' },
          { role: 'measure' },
        ],
      } as never,
      rows: names.map((name, i) => [`C-${i}`, name, `D-${i}`, '10']),
    });
  const [full, empty] = [named(['가', '나', null]), named([null, '나'])];
  expect([full.groupLabel, full.values[0].label]).toEqual(['고객 · 고객 이름', 'C-0 · 가']);
  expect([empty.groupLabel, empty.values[0].label]).toEqual(['고객 · 주문', 'C-0 · D-0']);
});

test('the full value below a revenue bubble preserves the returned decimals', () => {
  const data = boardValues({
    ...answer,
    column_types: ['varchar', 'decimal(38,6)'],
    rows: [
      ['Downtown', '1220.85'],
      ['Riverside', '1189.03'],
      ['Other', '9007199254740993.123456'],
    ],
  });
  const [downtown, riverside, other] = data.values;
  expect([downtown.value, downtown.exact]).toEqual(['1,220.85', '1,220.85']);
  expect([riverside.value, riverside.exact]).toEqual(['1,189.03', '1,189.03']);
  expect(other.exact).toBe('9,007,199,254,740,993.123456');
  expect(other.exact).not.toBe(other.value);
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

const read = (tables: number, joins: number) =>
  ({
    ...answer,
    read: {
      knowledge_version: 1,
      tables: Array.from({ length: tables }, (_, i) => ({ id: `t${i}`, label: `T${i}` })),
      joins: Array.from({ length: joins }, (_, i) => ({
        child: `t0.c${i}`,
        parent: `t1.id`,
        join: `j${i}`,
      })),
      joins_complete: true,
      rules: [],
      filters: [],
      periods: [],
    },
  }) as unknown as Answer;

test('up to three values over one table or one join are shown flat', () => {
  for (const count of [1, 2, 3]) expect(prefersFlatView(read(1, 0), count)).toBe(true);
  expect(prefersFlatView(read(2, 1), 3)).toBe(true);
});

test('more values, a wider read, or no record of the read keep the board', () => {
  expect(prefersFlatView(read(1, 0), 4)).toBe(false);
  expect(prefersFlatView(read(1, 0), 0)).toBe(false);
  expect(prefersFlatView(read(2, 2), 2)).toBe(false);
  expect(prefersFlatView(read(3, 2), 2)).toBe(false);
  expect(prefersFlatView({ ...answer, read: null } as unknown as Answer, 2)).toBe(false);
});

test('a typed numeric key does not become the bar height when the only sort measure is internal', async () => {
  const { answerModel } = await import('./answer-diorama');
  const answer = {
    rows: [['00123'], ['00234']],
    columns: ['Station'],
    column_schema: { version: 1, columns: [{ role: 'dimension' }] },
  } as unknown as Answer;
  const read = {
    joins_complete: true,
    knowledge_version: 1,
    tables: [],
    joins: [],
    periods: [],
    filters: [],
    ratios: [],
    rules: [],
  };
  const model = answerModel(answer, read, undefined, { hidden: '', period: () => '' });
  expect(model.bars.map((bar) => bar.value)).toEqual([null, null]);
});
