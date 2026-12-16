import { act } from '@testing-library/react';
import { expect, test } from 'vitest';
import i18n from '../i18n';
import {
  answerColumns,
  cellText,
  compareCells,
  csvCell,
  engineNumber,
  TEXT,
  type ColumnFormat,
} from './answer-columns';
import { answerTrend } from './answer-trend';
import type { KnowledgeSnapshot } from './knowledge';
import type { Answer } from './questions';

const snapshot = {
  tables: [
    {
      id: 'db.orders',
      columns: [
        { name: 'month_key', type: 'varchar' },
        { name: 'store_code', type: 'string' },
        { name: 'units', type: 'bigint' },
      ],
    },
  ],
  metrics: [],
  concepts: [],
} as unknown as KnowledgeSnapshot;

const answer = (over: Partial<Answer>): Answer =>
  ({ columns: [], rows: [], spec: null, ...over }) as unknown as Answer;

const specOf = (dimensions: [string, string | null][], measures: string[]) => ({
  measures: measures.map((label) => ({ metric: null, label, divide_by: null })),
  dimensions: dimensions.map(([column, time_grain]) => ({
    table: 'db.orders',
    column,
    label: column,
    time_grain,
  })),
  period: null,
  reason: '',
});

test.each([
  ['en', '2025/2'],
  ['ko', '2025년 2월'],
  ['ja', '2025年2月'],
])(
  'month labels keep their requested precision in the %s table, chart and CSV',
  async (language, fullDate) => {
    const previous = i18n.language;
    await act(() => i18n.changeLanguage(language));
    try {
      const monthly = answer({
        spec: specOf([['month', 'month']], ['sales']),
        columns: ['month', 'sales'],
        column_types: ['varchar', 'bigint'],
        rows: [
          ['2025-02', '1'],
          ['2025-12', '2'],
        ],
      });
      const formats = answerColumns(monthly);
      const [month] = formats;
      expect(cellText('2025-02', month)).toBe('2025-02');
      expect(cellText('2025-02', month, true)).toBe('2025-02');
      expect(answerTrend(monthly, formats, 1)?.xs).toEqual(['2025-02', '2025-12']);
      expect(csvCell('2025-02', month)).toBe('2025-02');
      for (const date of ['2025-02-01', '2025-02-01T00:00:00Z', '2025-2']) {
        expect(cellText(date, month)).toBe(fullDate);
      }
      for (const invalid of ['2025-00', '2025-13'])
        expect(cellText(invalid, month)).not.toBe(invalid);
      expect(cellText('2025-02', { ...month, grain: 'year' })).not.toBe('2025-02');
    } finally {
      await act(() => i18n.changeLanguage(previous));
    }
  },
);

test('a key written with digits is written as it came, whatever it looks like', () => {
  const grouped = answer({
    spec: specOf(
      [
        ['month_key', null],
        ['store_code', null],
      ],
      ['total'],
    ),
    columns: ['month_key', 'store_code', 'total'],
    rows: [['202606', '001', '1234567']],
  });
  const formats = answerColumns(grouped, snapshot);
  const [row] = grouped.rows;
  expect(row.map((v, i) => cellText(v, formats[i], true))).toEqual(['202606', '001', '1,234,567']);
  // Without knowledge the keys are still words: nothing is read from their values.
  const unknown = answerColumns(grouped);
  expect(row.map((v, i) => cellText(v, unknown[i], true))).toEqual(['202606', '001', '1,234,567']);
});

test('an answer no spec describes is words unless its engine says a column holds numbers', () => {
  const direct = answer({ columns: ['code', 'n'], rows: [['0042', '31']] });
  expect(answerColumns(direct).map((f) => f.numeric)).toEqual([false, false]);
  expect(cellText('0042', answerColumns(direct)[0])).toBe('0042');
  const told = answerColumns(direct, undefined, ['varchar', 'bigint']);
  expect(told.map((f) => f.numeric)).toEqual([false, true]);
  // Numbers to sort and set right, but no figure: nothing says it is a measure.
  expect(cellText('1234567', told[1])).toBe('1234567');
});

test("the engine's type wins over the spec: a measure the engine says is text is not a number", () => {
  const odd = answer({
    spec: specOf([['store_code', null]], ['label']),
    columns: ['store_code', 'label'],
    rows: [['001', '-']],
  });
  const [, measure] = answerColumns(odd, snapshot, ['varchar', 'varchar']);
  expect(measure).toMatchObject({ kind: 'measure', numeric: false });
  expect(cellText('-', measure)).toBe('-');
  expect(cellText('12', measure)).toBe('12');
});

test('a measure that is no number is written as it came, never as 0', () => {
  const [, figure] = answerColumns(
    answer({ spec: specOf([['store_code', null]], ['total']), columns: ['store_code', 'total'] }),
  );
  expect(cellText('n/a', figure)).toBe('n/a');
  expect(cellText(null, figure)).toBe('-');
  expect(cellText('0.0042', figure)).toBe('0.0042');
  expect(cellText('-0.0', figure)).toBe('0');
  expect(cellText('-0.0', figure, true)).toBe('0');
});

test("engine types that hold numbers, from Athena and from Ontop's XML Schema", () => {
  for (const type of [
    'bigint',
    'integer',
    'decimal(38,2)',
    'DOUBLE',
    'real',
    'xsd:integer',
    'http://www.w3.org/2001/XMLSchema#decimal',
    'xsd:nonNegativeInteger',
  ]) {
    expect(engineNumber(type), type).toBe(true);
  }
  for (const type of [
    '',
    undefined,
    'varchar',
    'varchar(10)',
    'char(3)',
    'date',
    'timestamp(3)',
    'boolean',
    'xsd:string',
    'xsd:dateTime',
    'array(bigint)',
    'map(varchar,bigint)',
  ]) {
    expect(engineNumber(type), String(type)).toBe(false);
  }
});

const numbers: ColumnFormat = { ...TEXT, numeric: true };

test('cells sort as numbers only in a column of numbers, words by their digits, empties last', () => {
  const sorted = (values: (string | null)[], format: ColumnFormat) =>
    [...values].sort((a, b) => compareCells(a, b, format));
  expect(sorted(['10', '9', null, '-1', '2.5'], numbers)).toEqual(['-1', '2.5', '9', '10', null]);
  expect(sorted(['item 10', 'item 2', null, 'item 1'], TEXT)).toEqual([
    'item 1',
    'item 2',
    'item 10',
    null,
  ]);
  expect(sorted(['010', '9', '1'], TEXT)).toEqual(['1', '9', '010']);
});

test('a cell that starts like a formula reaches a spreadsheet as words', () => {
  for (const [value, cell] of [
    ['=1+2', "'=1+2"],
    ['+7', "'+7"],
    ['-7', "'-7"],
    ['@SUM(A1)', "'@SUM(A1)"],
    ['\tx', "'\tx"],
    ['\rx', `"'\rx"`],
    ['=HYPERLINK("http://x","y")', `"'=HYPERLINK(""http://x"",""y"")"`],
    ['a,b', '"a,b"'],
    ['plain', 'plain'],
  ] as const) {
    expect(csvCell(value, TEXT), value).toBe(cell);
  }
  // A number in a column of numbers is left as it is; a non-number there is still words.
  expect(csvCell('-7', numbers)).toBe('-7');
  expect(csvCell('-1e3', numbers)).toBe('-1e3');
  expect(csvCell('-x', numbers)).toBe("'-x");
  expect(csvCell(null, numbers)).toBe('');
});

test("the answer's own column types are read, and a position the engine left empty falls back", () => {
  const direct = answer({
    columns: ['store_code', 'orders'],
    rows: [['0042', '31']],
    column_types: ['varchar', 'bigint'],
  });
  expect(answerColumns(direct).map((f) => f.numeric)).toEqual([false, true]);
  // '' at a position: that column's type is not known, so the spec and knowledge decide.
  const partly = answer({
    spec: specOf([['units', null]], ['total']),
    columns: ['units', 'total'],
    rows: [['7', '12']],
    column_types: ['', 'varchar'],
  });
  const [units, total] = answerColumns(partly, snapshot);
  expect(units.numeric).toBe(true);
  expect(total).toMatchObject({ kind: 'measure', numeric: false });
  // An answer stored before column types were kept has none: nothing changes for it.
  expect(answerColumns(answer({ columns: ['n'], rows: [['1']] })).map((f) => f.numeric)).toEqual([
    false,
  ]);
});

test("a group of no value is shown in the reader's language", async () => {
  expect(cellText('(값 없음)', TEXT)).toBe('(값 없음)');
  await act(() => i18n.changeLanguage('ja'));
  try {
    expect(cellText('(값 없음)', TEXT)).toBe('(値なし)');
    expect(cellText('값 없음', TEXT)).toBe('값 없음');
  } finally {
    await act(() => i18n.changeLanguage('ko'));
  }
});

test('a numeric-looking group key is never formatted as an omitted sort measure in the table or CSV', () => {
  const grouped = answer({
    spec: specOf(
      [
        ['category', null],
        ['ticket', null],
      ],
      ['volume', 'ordering reference'],
    ),
    columns: ['category', 'ticket', 'volume'],
    rows: [['A', '00123456', '12000']],
    column_schema: {
      version: 1,
      columns: [{ role: 'dimension' }, { role: 'dimension' }, { role: 'measure' }],
    },
  });
  const typed = answerColumns(grouped, undefined, ['varchar', 'bigint', 'bigint']);
  expect(typed.map((f) => f.kind)).toEqual(['label', 'label', 'measure']);
  expect(cellText(grouped.rows[0][1], typed[1], true)).toBe('00123456');
  expect(csvCell(grouped.rows[0][1], typed[1])).toBe('00123456');
  expect(csvCell('+001', answerColumns(grouped)[1])).toBe("'+001");
  expect(cellText(grouped.rows[0][2], typed[2], true)).toBe('12,000');
  const legacy = answerColumns({ ...grouped, column_schema: undefined });
  expect(legacy.map((f) => f.kind)).toEqual(['label', 'measure', 'measure']);
  const malformed = answerColumns({
    ...grouped,
    column_schema: { version: 1, columns: [{ role: 'dimension' }] },
  });
  expect(malformed).toEqual(legacy);
});

test('USD amount cells retain their cents and numeric ordering across table and overview views', async () => {
  const previous = i18n.language;
  await act(() => i18n.changeLanguage('en'));
  try {
    const answerWithAmounts = answer({
      columns: ['Revenue', 'Payment count'],
      column_readings: ['usd', 'number'],
      column_types: ['decimal(38,2)', 'bigint'],
      rows: [['1220.85', '12']],
    });
    const [amount, count] = answerColumns(answerWithAmounts);
    expect(cellText('1220.85', amount)).toBe('$1,220.85');
    expect(cellText('1220.85', amount, true)).toBe('$1,220.85');
    expect(cellText('0', amount)).toBe('$0.00');
    expect(cellText(null, amount)).toBe('-');
    expect(cellText('9007199254740993.01', amount, true)).toBe('$9,007,199,254,740,993.01');
    expect(cellText('12', count)).toBe('12');
    expect(compareCells('11.50', '9.10', amount)).toBeGreaterThan(0);
    expect(csvCell('1220.85', amount)).toBe('1220.85');
  } finally {
    await act(() => i18n.changeLanguage(previous));
  }
});
