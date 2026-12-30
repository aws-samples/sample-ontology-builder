import { act } from '@testing-library/react';
import { expect, test } from 'vitest';
import i18n from '../i18n';
import {
  answerColumns,
  cellText,
  compareCells,
  csvCell,
  engineNumber,
  figure,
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

const stores = {
  ...snapshot,
  tables: [
    {
      id: 'shop.stores',
      name: 'stores',
      columns: [
        { name: 'store_id', type: 'bigint', role: 'identifier' },
        // An ID beside empty ones, kept in a type with fractions.
        { name: 'region_id', type: 'double', role: 'identifier' },
        { name: 'opened', type: 'bigint', role: 'time' },
        { name: 'seats', type: 'bigint', role: 'measure' },
        { name: 'rating', type: 'decimal(3,2)', role: 'measure' },
      ],
    },
  ],
} as unknown as KnowledgeSnapshot;

test.each([
  ['the knowledge', stores, [false, false, false, true, true, true]],
  ['the type and the SQL alone', undefined, [false, true, false, false, true, true]],
])(
  'a number no measure says is an amount where it has fractions, is counted or is stored as one: by %s',
  (_name, knowledge, amounts) => {
    const direct = answer({
      engine: 'direct',
      sql: `SELECT s.store_id, s.region_id, s.opened, MAX(s.seats) AS seats, s.rating, COUNT(*) AS n
        FROM shop.stores s JOIN shop.orders o ON o.store_id = s.store_id GROUP BY 1, 2, 3, 5`,
      columns: ['store_id', 'region_id', 'opened', 'seats', 'rating', 'n'],
      column_types: ['bigint', 'double', 'bigint', 'bigint', 'decimal(3,2)', 'bigint'],
      rows: [['10042', '3.0', '2019', '1200', '4.10', '1234567']],
    });
    const formats = answerColumns(direct, knowledge);
    expect(formats.map((f) => Boolean(f.amount))).toEqual(amounts);
    // Where it stands, and no letter of it: nothing says it is a measure.
    expect(formats.every((f) => f.kind === 'label' && f.numeric)).toBe(true);
    expect(direct.rows[0].map((v, i) => cellText(v, formats[i], true))).toEqual(direct.rows[0]);
    expect(direct.rows[0].map((v, i) => figure(v, formats[i]))).toEqual(Array(6).fill(null));
  },
);

test('an ID under the name its count had inside is still an ID, and the count an amount', () => {
  const direct = answer({
    engine: 'direct',
    sql: `SELECT q.code, q.n FROM (
      SELECT COUNT(*) AS code, s.store_id AS n FROM shop.stores s GROUP BY s.store_id
    ) AS q (n, code)`,
    columns: ['code', 'n'],
    column_types: ['bigint', 'bigint'],
    rows: [['10042', '2']],
  });
  for (const knowledge of [stores, undefined])
    expect(answerColumns(direct, knowledge).map((f) => Boolean(f.amount))).toEqual([false, true]);
});

test('what a spec lists, or groups its measures by, is an amount by the same rule', () => {
  const [columns, types] = [
    ['store_id', 'region_id', 'seats', 'rating'],
    ['bigint', 'double', 'bigint', 'decimal(3,2)'],
  ];
  const asked = (measures: string[]) => {
    const spec = specOf(
      columns.map((c) => [c, null]),
      measures,
    );
    return answer({
      spec: { ...spec, dimensions: spec.dimensions.map((d) => ({ ...d, table: 'shop.stores' })) },
      columns: [...columns, ...measures],
      column_types: [...types, ...measures.map(() => 'bigint')],
    });
  };
  const amounts = (one: Answer) => answerColumns(one, stores).map((f) => Boolean(f.amount));
  expect(amounts(asked([]))).toEqual([false, false, true, true]);
  // A measure is a figure already, and stands as one.
  expect(amounts(asked(['orders']))).toEqual([false, false, true, true, false]);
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

test.each(['direct', 'ontop'] as const)(
  'a share in %s SQL with no spec keeps the server unit in the card and table',
  (engine) => {
    const reply = answer({
      engine,
      columns: ['Branch', 'Share'],
      column_types: ['bigint', engine === 'direct' ? 'double' : 'xsd:decimal'],
      column_readings: ['', 'percent'],
      rows: [['00017', '0.1275']],
    });
    const [branch, share] = answerColumns(reply);
    expect(cellText('00017', branch)).toBe('00017');
    expect(share).toMatchObject({ kind: 'measure', numeric: true, reading: 'percent' });
    for (const full of [false, true]) {
      expect(cellText('0.1275', share, full)).toBe('12.75%');
      expect(cellText('0', share, full)).toBe('0%');
      expect(cellText('1', share, full)).toBe('100%');
      expect(cellText(null, share, full)).toBe('-');
      expect(cellText('12.75%', share, full)).toBe('12.75%');
    }
    expect(figure('0.1275', share)).toBe(0.1275);
    expect(csvCell('0.1275', share)).toBe('0.1275');
    expect(reply.rows).toEqual([['00017', '0.1275']]);
  },
);

test('the server can describe a share without an engine type or a known output role', () => {
  const reply = answer({ columns: ['Group', 'Value'], column_readings: ['', 'percent'] });
  const [key, value] = answerColumns(reply);
  expect(cellText('001', key)).toBe('001');
  expect(cellText('0.1275', value)).toBe('12.75%');
  for (const role of ['unknown', 'measure'] as const) {
    const [, named] = answerColumns({
      ...reply,
      column_schema: { version: 1, columns: [{ role: 'dimension' }, { role }] },
    });
    expect(cellText('0.1275', named)).toBe('12.75%');
  }
});

test('an already scaled SQL amount or an uncertain layout must not be rescaled', () => {
  const original = answer({
    engine: 'direct',
    columns: ['Group', 'Share (%)'],
    column_types: ['bigint', 'double'],
  });
  for (const column_readings of [undefined, [], ['', ''], ['', 'number'], ['', 'percent', '']]) {
    const [, value] = answerColumns({ ...original, column_readings });
    expect(cellText('12.75', value)).toBe('12.75');
    expect(cellText('0.1275', value, true)).toBe('0.1275');
  }
  const share = { ...original, column_readings: ['', 'percent'] };
  const projection = answerColumns({
    ...share,
    column_schema: { version: 1, columns: [{ role: 'measure' }] },
  });
  expect(cellText('0.1275', projection[1])).toBe('0.1275');
  for (const types of [['bigint', 'varchar'], ['bigint']]) {
    const [, value] = answerColumns(share, undefined, types);
    expect(cellText('00017', value)).toBe('00017');
  }
});

test('a conflicting share marker cannot format a key, its label or its kind as a percentage', () => {
  const result = answer({
    engine: 'ontop',
    columns: ['Key', 'Label', 'Kind', 'Share'],
    column_types: ['bigint', 'bigint', 'bigint', 'double'],
    column_schema: {
      version: 1,
      columns: [
        { role: 'dimension' },
        { role: 'dimension_label', of: 0 },
        { role: 'dimension_kind', of: 0 },
        { role: 'measure' },
      ],
    },
    column_readings: ['percent', 'percent', 'percent', 'percent'],
  });
  const formats = answerColumns(result);
  for (const key of formats.slice(0, 3)) {
    expect(key.kind).toBe('label');
    expect(cellText('001', key)).toBe('001');
  }
  expect(cellText('0.1275', formats[3])).toBe('12.75%');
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

test.each(['ko', 'en', 'ja'])(
  'a ranked table keeps the requested places in %s after projection',
  async (language) => {
    const previous = i18n.language;
    await act(() => i18n.changeLanguage(language));
    try {
      const spec = specOf([['code', null]], ['hidden', 'weighted', 'raw', 'factor']);
      const ranked = answer({
        spec: {
          ...spec,
          measures: spec.measures.map((m, i) => ({ ...m, decimals: [0, 3, null, null][i] })),
        },
        columns: ['code', 'factor', 'raw', 'weighted'],
        column_schema: {
          version: 1,
          columns: [
            { role: 'dimension' },
            { role: 'measure' },
            { role: 'measure' },
            { role: 'measure' },
          ],
        },
        column_types: ['bigint', 'double', 'decimal(10,5)', 'decimal(10,5)'],
        rows: [
          ['00123', '2.431489123764225', '68.21300', '272.85200'],
          ['00124', '4', '52.39', '157.18'],
        ],
      });
      const formats = answerColumns(ranked);
      const shown = ranked.rows.map((row) => row.map((v, i) => cellText(v, formats[i])));
      expect(shown).toEqual([
        ['00123', '2.431', '68.213', '272.852'],
        ['00124', '4', '52.39', '157.180'],
      ]);
      expect(cellText(ranked.rows[0][1], formats[1], true)).toBe('2.431489123764225');
      expect(cellText(ranked.rows[1][3], formats[3], true)).toBe('157.180');
      expect(csvCell(ranked.rows[0][3], formats[3])).toBe('272.85200');
    } finally {
      await act(() => i18n.changeLanguage(previous));
    }
  },
);

test('zero places, shares and large exact amounts respect explicit places in their own units', () => {
  const spec = specOf([], ['rank', 'share', 'amount', 'score']);
  const [rank, share, amount, score] = answerColumns(
    answer({
      spec: {
        ...spec,
        measures: spec.measures.map((m, i) => ({ ...m, decimals: [0, 3, 3, 3][i] })),
      },
      columns: ['rank', 'share', 'amount', 'score'],
      column_readings: ['number', 'percent', 'usd', 'number'],
    }),
  );
  expect(cellText('120000.0', rank)).toBe('120,000');
  expect(cellText('0.91470', share)).toBe('91.470%');
  expect(cellText('0.91470', share, true)).toBe('91.470%');
  expect(cellText('9007199254740993.4565', amount)).toBe('US$9,007,199,254,740,993.457');
  expect(cellText('9007199254740993.4565', amount, true)).toBe('US$9,007,199,254,740,993.4565');
  expect(cellText('0', score)).toBe('0.000');
  expect(cellText('-0.0001', score)).toBe('0.000');
  expect(cellText('n/a', score)).toBe('n/a');
  expect(cellText(null, score)).toBe('-');
  expect(cellText('100000.123499999999999999', score)).toBe('100,000.123');
});

test('missing, ambiguous or malformed requested places leave returned digits intact', () => {
  for (const decimals of [-1, 7, 1.5, null]) {
    const spec = specOf([], ['score']);
    const [format] = answerColumns(
      answer({
        spec: { ...spec, measures: [{ ...spec.measures[0], decimals }] },
        columns: ['score'],
      }),
    );
    expect(cellText('1.23456', format)).toBe('1.23456');
  }
  const spec = specOf([], ['A', 'A']);
  const formats = answerColumns(
    answer({
      spec: { ...spec, measures: spec.measures.map((m, i) => ({ ...m, decimals: i })) },
      columns: ['A', 'B'],
    }),
  );
  expect(formats.map((f) => cellText('9.12345', f))).toEqual(['9.12345', '9.12345']);
});

test('a fallback query may interleave measures with ranks and append an extra output', () => {
  const spec = specOf(
    [
      ['id', null],
      ['event', null],
    ],
    ['base', 'weighted', 'rank', 'position'],
  );
  const reply = answer({
    engine: 'direct',
    spec: {
      ...spec,
      measures: spec.measures.map((m, i) => ({ ...m, decimals: i < 2 ? 3 : null })),
    },
    columns: ['id', 'event', 'weighted', 'rank', 'base', 'position', 'overlap'],
    column_types: ['bigint', 'varchar', 'double', 'bigint', 'double', 'bigint', 'bigint'],
    rows: [['0001', 'B', '157.18', '11', '52.39', '5', '1']],
  });
  const formats = answerColumns(reply);
  expect(reply.rows[0].map((v, i) => cellText(v, formats[i]))).toEqual([
    '0001',
    'B',
    '157.180',
    '11',
    '52.390',
    '5',
    '1',
  ]);
  const schema: Answer['column_schema'] = {
    version: 1,
    columns: reply.columns.map(() => ({ role: 'dimension' })),
  };
  const labels = answerColumns({ ...reply, column_schema: schema });
  expect(cellText('0001', labels[2])).toBe('0001');
});

test('preserve a named percentage while its scale is unresolved, even with requested places', () => {
  const spec = specOf([], ['volume', 'fill (%)']);
  const reply = answer({
    columns: ['volume', 'fill (%)'],
    rows: [['38', '0.381']],
    spec: {
      ...spec,
      measures: [
        spec.measures[0],
        { ...spec.measures[1], decimals: 1, derive: { op: 'ratio', of: 0, other: null } },
      ],
    },
  });
  const [, raw] = answerColumns(reply);
  expect(cellText('0.381', raw)).toBe('0.381');
  expect(cellText('38.1', raw)).toBe('38.1');
  const [, fraction] = answerColumns({ ...reply, column_readings: ['number', 'percent'] });
  expect(cellText('0.381', fraction)).toBe('38.1%');
});

test.each([
  ['ko', '%p'],
  ['en', ' pp'],
  ['ja', 'ポイント'],
])(
  'a signed gap of two shares reads in points, apart from a relative change (%s)',
  async (lang, unit) => {
    const previous = i18n.language;
    try {
      await act(() => i18n.changeLanguage(lang));
      const spec = specOf([], ['relative', 'gap (%)', 'plain', 'small', 'free']);
      const [gap, plain, rate, tiny, free] = answerColumns(
        answer({
          spec: {
            ...spec,
            measures: spec.measures.map((m, i) => ({ ...m, decimals: [1, 1, 3, 6, undefined][i] })),
          },
          columns: ['gap (%)', 'plain', 'relative', 'small', 'free'],
          column_readings: [
            'percentage_points',
            'number',
            'percent',
            'percentage_points',
            'percentage_points',
          ],
        }),
      );
      expect(cellText('-0.233', gap)).toBe(`-23.3${unit}`);
      expect(cellText('-0.233', gap, true)).toBe(`-23.3${unit}`);
      expect(cellText('0.5', gap)).toBe(`50.0${unit}`);
      expect(cellText('-0.0001', gap)).toBe(`0.0${unit}`);
      expect(cellText('0.00000001', tiny)).toBe(`0.000001${unit}`);
      // Asked in no number of places it is shown as a share is: short, and longer in the detail.
      expect(cellText('-0.23333333333333328', free)).toBe(`-23.3${unit}`);
      expect(cellText('-0.23333333333333328', free, true)).toBe(`-23.3333${unit}`);
      expect(cellText('-0.233', plain)).toBe('-0.233');
      expect(cellText('-0.318', rate)).toBe('-31.8%');
      expect(cellText(null, gap)).toBe('-');
      expect(csvCell('-0.233', gap)).toBe('-0.233');
      expect(figure('-0.233', gap)).toBe(-0.233);
    } finally {
      await act(() => i18n.changeLanguage(previous));
    }
  },
);

test('a label alone cannot assign a point unit or repair a partial reading list', () => {
  const spec = specOf([], ['gap', 'rate']);
  for (const column_readings of [[], ['percentage_points']]) {
    const [gap] = answerColumns(answer({ spec, columns: ['gap', 'rate'], column_readings }));
    expect(cellText('0.25', gap)).toBe('0.25');
  }
  const [projected] = answerColumns(
    answer({ columns: ['gap'], column_readings: ['percentage_points'] }),
  );
  expect(cellText('0.25', projected)).toBe('25%p');
});
