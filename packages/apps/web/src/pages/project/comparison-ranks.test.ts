import { expect, test } from 'vitest';
import { comparisonRanks, rankedMeasure, supportedRanks } from './comparison-ranks';

const headers = ['선착장', '입항 (순위)', '출항 (순위)'];
const row = ['Dock-Q', '1,234.710 (18위)', '−46.520 (21위)'];

test('preserves displayed scores, tied ranks and source order without reranking a subset', () => {
  expect(comparisonRanks(headers, [row, ['Dock-K', '1,234.710 (18위)', '+6.125 (13위)']])).toEqual({
    key: '선착장',
    tag: '순위',
    left: '입항',
    right: '출항',
    entries: [
      { id: 'Dock-Q', a: 18, b: 21, valueA: '1,234.710', valueB: '−46.520' },
      { id: 'Dock-K', a: 18, b: 13, valueA: '1,234.710', valueB: '+6.125' },
    ],
  });
});

test.each([
  ['순위', '(18 위)', '(21위)'],
  ['전체 순위', '（18위）', '（21위）'],
  ['順位', '（第18位）', '（第21位）'],
  ['全体順位', '(18位)', '(21位)'],
  ['Rank', '(rank 18)', '(Rank 21)'],
  ['Overall Rank', '(Rank #18)', '(Rank #21)'],
  ['rank', '(18th)', '(21st)'],
  ['Ranking', '(#18)', '(#21)'],
  ['順位', '＃18', '＃21'],
  ['순위', '#18', '#21'],
])('accepts explicit %s markers %s and %s', (title, a, b) => {
  const table = comparisonRanks(
    [' Dock ', 'Arrival (Net) (' + title + ')', 'Departure（' + title + '）'],
    [['  Dock-X ', ' -89.430 ' + a, ' 62 ' + b + ' ']],
  );
  expect(table).toEqual({
    key: 'Dock',
    tag: title,
    left: 'Arrival (Net)',
    right: 'Departure',
    entries: [{ id: 'Dock-X', a: 18, b: 21, valueA: '-89.430', valueB: '62' }],
  });
});

test.each([
  ['선착장', '입항', '출항'],
  ['선착장', '입항 (순위)', '출항 (전체 순위)'],
  ['선착장', '입항 (rank)', '출항 (overall rank)'],
  ['선착장', '입항 (順位)', '출항 (全体順位)'],
  ['선착장', '입항 (순위)', '출항 (회)'],
  ['선착장', '입항 (순위)', '출항 (Rank)'],
  ['선착장', '입항 (순위) 추정', '출항 (순위)'],
  ['선착장', '입항 (순위）', '출항 (순위)'],
  ['선착장', '입항 (순위)', '입항 (순위)'],
  ['선착장', '(순위)', '출항 (순위)'],
  ['선착장', '선착장 (순위)', '출항 (순위)'],
  ['', '입항 (순위)', '출항 (순위)'],
  [...headers, '비고'],
  headers.slice(0, 2),
])('requires exactly three distinct, consistently labelled headers %s / %s / %s', (...labels) => {
  expect(comparisonRanks(labels, [row])).toBeNull();
});

test('keeps ambiguous or incomplete tables in the original representation', () => {
  expect(comparisonRanks(headers, [])).toBeNull();
  for (const invalid of [
    row.slice(0, 2),
    ['Dock-Y', row[1], row[2], ''],
    ['', row[1], row[2]],
    ['—', row[1], row[2]],
    [' Dock-Q ', row[1], row[2]],
    ['Dock-Y', '76.201 (#32)', '77.211 (#75)'],
  ]) {
    expect(comparisonRanks(headers, [row, invalid])).toBeNull();
  }
});

test.each([
  '76.201',
  '(18위)',
  '76.201 (18)',
  '76.201 (18회)',
  '76.201 (18위권)',
  '76.201 (18位)',
  '76.201 (18위）',
  '76.201 (18위) text',
  '76.201 (18위) (22위)',
  '76.201 (#18)',
  '76.201 (0위)',
  '76.201 (-18위)',
  '76.201 (018위)',
  '76.201 (18.25위)',
  '76.201 (9007199254740992위)',
  '76.201 #-18',
  'N/A (18위)',
  '76.201% (18위)',
  '7,62.01 (18위)',
  '76.201 kg (18위)',
])('a single invalid or inconsistent cell prevents partial charting: %s', (cell) => {
  expect(comparisonRanks(headers, [row, ['Dock-Y', row[1], cell]])).toBeNull();
});

test.each(['11st', '12nd', '13rd', '22th', '38th place', 'Rank -12', '12', '12 kg'])(
  'rejects non-ordinal or malformed English tags %s',
  (tag) => {
    expect(
      comparisonRanks(
        ['Dock', 'A (rank)', 'B (rank)'],
        [['Z', '64 (' + tag + ')', '12 (' + tag + ')']],
      ),
    ).toBeNull();
  },
);

const parsed = comparisonRanks(headers, [row, ['Dock-K', '1,234.710 (18위)', '+6.125 (13위)']])!;
const columns = ['출항', '입항 순위', '선착장', '출항 순위', '입항', '참고'];
const rows = [
  ['6.125000', '18', 'Dock-K', '13', '1234.71', null],
  ['-46.52', '18', 'Dock-Q', '21', '1234.71000', null],
];

test('matches a single source by name and ID with reordered rows, extra columns and tied ranks', () => {
  const unrelated = { columns: ['선착장'], rows: [['Dock-K'], ['Dock-Q']] };
  expect(supportedRanks(parsed, [unrelated, { columns, rows }])).toBeTruthy();
  expect(supportedRanks(parsed, [unrelated])).toBe(false);
  expect(
    supportedRanks(parsed, [
      { columns, rows },
      { columns, rows },
    ]),
  ).toBe(false);
  const conflict = [rows[0], ['-42.6', ...rows[1].slice(1)]];
  expect(
    supportedRanks(parsed, [
      { columns, rows },
      { columns, rows: conflict },
    ]),
  ).toBe(false);
});

test.each([
  ['Arrival overall rank', 'Departure Overall Rank'],
  ['入港全体順位', '出港全体順位'],
  ['入港の順位', '出港 順位'],
])('recognizes a rank column for each named measure, %s and %s', (ra, rb) => {
  const [left, right] = ra.startsWith('Arrival') ? ['Arrival', 'Departure'] : ['入港', '出港'];
  const labels = [right, ra, parsed.key, rb, left, 'Note'];
  const tag = ra.startsWith('Arrival') ? 'Overall rank' : ra.includes('全体') ? '全体順位' : '順位';
  expect(supportedRanks({ ...parsed, left, right, tag }, [{ columns: labels, rows }])).toBeTruthy();
});

test('rejects unnamed, duplicate, swapped or loosely associated ranks and measures', () => {
  for (const [index, label] of [
    [0, '입항'],
    [0, '출항량'],
    [1, '입항 전체 순위'],
    [1, '전체 순위'],
    [2, '지점'],
    [3, '출항 목표 순위'],
    [3, '출항 순위 차이'],
    [5, '선착장'],
    [5, '입항 순위'],
  ] as const) {
    expect(supportedRanks(parsed, [{ columns: columns.with(index, label), rows }])).toBe(false);
  }
  expect(
    supportedRanks(parsed, [{ columns: columns.with(1, columns[3]).with(3, columns[1]), rows }]),
  ).toBe(false);
});

test('rejects subsets, supersets, duplicate keys, incomplete rows and differently rounded scores', () => {
  for (const invalid of [
    rows.slice(1),
    [...rows, rows[0].with(2, 'Dock-P')],
    [rows[0], rows[0]],
    [rows[0], rows[1].slice(0, -1)],
    [rows[0], rows[1].with(2, 'Dock-P')],
    [rows[0], rows[1].with(2, null)],
    [rows[0], rows[1].with(3, '19')],
    [rows[0], rows[1].with(4, '1234.710000000000000001')],
    [rows[0], rows[1].with(0, null)],
    [rows[0], rows[1].with(0, '46.52')],
  ]) {
    expect(supportedRanks(parsed, [{ columns, rows: invalid }])).toBe(false);
  }
});

test('only the source can supply the overall scope on both axes', () => {
  const underlying = ['출항', '입항 전체 순위', '선착장', '출항 전체 순위', '입항', '참고'];
  expect(supportedRanks(parsed, [{ columns: underlying, rows }])).toMatchObject({
    tag: '전체 순위',
  });
  expect(supportedRanks({ ...parsed, tag: '전체 순위' }, [{ columns, rows }])).toBe(false);
});

test('a rank is of the figure its name begins with, where the rows run one way along it', () => {
  const columns = ['ID', 'Score', 'Score rank'];
  const rows = (...scores: (string | null)[]) => scores.map((score, i) => [`${i}`, score, `${i}`]);
  expect(rankedMeasure(columns, rows('10', '9.5', '9.5', '2'), 2)).toEqual({
    at: 1,
    lowest: false,
  });
  expect(rankedMeasure(columns, rows('-3', '2', '10'), 2)).toEqual({ at: 1, lowest: true });
  // Not in order, all the same, one alone, or one that is not there.
  for (const scores of [['10', '2', '9.5'], ['7', '7'], ['7'], ['9', null, '2']])
    expect(rankedMeasure(columns, rows(...scores), 2)).toBeNull();
  // One of two it is told by, of no figure by its name, or of two.
  const both = ['ID', 'Score', 'Score rank', 'Score overall rank'];
  expect(rankedMeasure(both, rows('10', '2'), 2)).toBeNull();
  expect(rankedMeasure(['ID', 'Score', 'Place'], rows('10', '2'), 2)).toBeNull();
  expect(
    rankedMeasure(
      ['Score', 'Score', 'Score rank'],
      [
        ['3', '3', '1'],
        ['2', '2', '2'],
      ],
      2,
    ),
  ).toBeNull();
});
