import { TEXT, type ColumnFormat } from './answer-columns';
import { answerTrend } from './answer-trend';
import type { Answer } from './questions';

const month: ColumnFormat = { ...TEXT, kind: 'time', grain: 'month' };
const amount: ColumnFormat = { ...TEXT, kind: 'measure', numeric: true };

function trend(dimensions: ColumnFormat[], rows: Answer['rows']) {
  return answerTrend({ rows } as Answer, [...dimensions, amount], dimensions.length);
}

test('two time dimensions cannot share one axis even when their pairs are unique', () => {
  expect(
    trend(
      [month, month],
      [
        ['2026-01', '2026-03', '910'],
        ['2026-01', '2026-04', '5'],
        ['2026-02', '2026-05', '12'],
      ],
    ),
  ).toBeNull();
});

test.each(['5', '910', null])(
  'a second value (%s) cannot replace a point at the same time',
  (v) => {
    expect(
      trend(
        [month, TEXT],
        [
          ['2026-01', 'A', '910'],
          ['2026-01', 'A', v],
          ['2026-02', 'A', '12'],
        ],
      ),
    ).toBeNull();
  },
);

test('two different keys with the same legend cannot become one line across months', () => {
  expect(
    trend(
      [month, TEXT, TEXT],
      [
        ['2026-01', 'A · B', 'C', '910'],
        ['2026-02', 'A', 'B · C', '12'],
      ],
    ),
  ).toBeNull();
  expect(
    trend(
      [month, TEXT],
      [
        ['2026-01', null, '910'],
        ['2026-02', '-', '12'],
      ],
    ),
  ).toBeNull();
});

test('each point needs a time and an unambiguous axis label', () => {
  expect(
    trend(
      [month],
      [
        [null, '910'],
        ['2026-02', '12'],
      ],
    ),
  ).toBeNull();
  expect(
    trend(
      [month],
      [
        ['2026-02-01', '910'],
        ['2026-02-15', '12'],
      ],
    ),
  ).toBeNull();
});

test('distinct groups can still share a month, with gaps and zeroes intact', () => {
  expect(
    trend(
      [month, TEXT],
      [
        ['2026-02', 'A', '0'],
        ['2026-01', 'B', '5'],
        ['2026-01', 'A', '910'],
      ],
    ),
  ).toEqual({
    xs: ['2026-01', '2026-02'],
    series: [
      { name: 'A', values: [910, 0] },
      { name: 'B', values: [5, null] },
    ],
  });
});
