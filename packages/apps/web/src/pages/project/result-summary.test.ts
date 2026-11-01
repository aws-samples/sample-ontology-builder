import { expect, test } from 'vitest';
import i18n from '../../i18n';
import type { KnowledgeSnapshot, MetricKnowledge, TableKnowledge } from '../../lib/knowledge';
import type { Answer, Question } from '../../lib/questions';
import { emptyResultItems } from './result-summary';

const east = `table_${'a'.repeat(32)}`;
const west = `table_${'b'.repeat(32)}`;
const table = (id: string, label: string, source_name = '') =>
  ({ id, label, source_name, name: 'records', columns: [] }) as unknown as TableKnowledge;
const metric = (id: string, table: string, divide_by: string | null = null) =>
  ({ id, table, divide_by, status: 'valid' }) as MetricKnowledge;
const snapshot = (
  tables: TableKnowledge[] = [table(east, '구매 요청 (동부)'), table(west, '구매 요청 (서부)')],
  metrics: MetricKnowledge[] = [],
) => ({ tables, metrics }) as KnowledgeSnapshot;
const dimension = (table: string) => ({ table, column: 'id', label: 'Record', time_grain: null });
const measure = (fields: Partial<NonNullable<Answer['spec']>['measures'][number]> = {}) => ({
  metric: null,
  divide_by: null,
  label: 'Count',
  aggregation: 'count',
  table: east,
  ...fields,
});
const answer = (fields: Partial<Answer> = {}): Answer => ({
  question: 'Show the requested records.',
  status: 'answered',
  engine: 'queryspec',
  spec: { measures: [], dimensions: [dimension(east)], period: null, reason: '' },
  sql: 'SELECT id FROM records',
  columns: ['Record'],
  rows: [],
  notes: [],
  message: '',
  clarification: null,
  knowledge_version: 1,
  elapsed_ms: {},
  scanned_bytes: 0,
  ...fields,
});
const question = (id = 'q1', fields: Partial<Question> = {}): Question => ({
  id,
  conversation_id: 'conversation',
  question: 'Show the requested records.',
  asked_at: '2026-11-01T00:00:00Z',
  finished_at: '2026-11-01T00:00:01Z',
  status: 'answered',
  answer: answer(),
  error: '',
  term_answer: null,
  knowledge_added: null,
  ...fields,
});

test('empty rows keep input order, original questions, and distinct region labels', () => {
  const western = question('west', {
    answer: answer({
      spec: { measures: [], dimensions: [dimension(west)], period: null, reason: '' },
    }),
  });
  const eastern = question('east');
  const items = emptyResultItems([western, eastern], snapshot());
  expect(items.map((item) => item.title)).toEqual(['구매 요청 (서부)', '구매 요청 (동부)']);
  expect(items[0].question).toBe(western);
  expect(items[1].question).toBe(eastern);
});

test('the first projected dimension supplies the title rather than read-table ordering', () => {
  const found = question('q', {
    answer: answer({
      spec: {
        measures: [],
        dimensions: [dimension(west), dimension(east)],
        period: null,
        reason: '',
      },
      read: {
        tables: [
          { id: east, label: 'Other rows' },
          { id: west, label: 'Requested rows' },
        ],
      } as Answer['read'],
    }),
  });
  expect(emptyResultItems([found], snapshot())[0].title).toBe('구매 요청 (서부)');
});

test('a published measure base wins over a joined output dimension', () => {
  const found = question('q', {
    answer: answer({
      spec: {
        measures: [measure({ metric: 'requests', table: undefined })],
        dimensions: [dimension(west)],
        period: null,
        reason: '',
      },
    }),
  });
  expect(emptyResultItems([found], snapshot(undefined, [metric('requests', east)]))[0].title).toBe(
    '구매 요청 (동부)',
  );
});

test('multiple simple measures on one base can share its title', () => {
  const found = question('q', {
    answer: answer({
      spec: {
        measures: [measure(), measure({ label: 'Total', aggregation: 'sum' })],
        dimensions: [],
        period: null,
        reason: '',
      },
    }),
  });
  expect(emptyResultItems([found], snapshot())[0].title).toBe('구매 요청 (동부)');
});

test.each(['mixed-bases', 'unknown-metric', 'derived', 'cross-table-ratio'] as const)(
  '%s falls back to the complete readable question',
  (kind) => {
    const measures =
      kind === 'mixed-bases'
        ? [measure(), measure({ table: west })]
        : kind === 'unknown-metric'
          ? [measure({ metric: 'unknown' })]
          : kind === 'derived'
            ? [measure({ derive: { op: 'share', of: 0 } })]
            : [measure({ divide_by: 'denominator' })];
    const found = question('q', {
      question: `Compare ${east} with ${west}`,
      answer: answer({
        spec: { measures, dimensions: [], period: null, reason: '' },
      }),
    });
    expect(
      emptyResultItems([found], snapshot(undefined, [metric('denominator', west)]))[0].title,
    ).toBe('Compare 구매 요청 (동부) with 구매 요청 (서부)');
  },
);

test('saved read labels remain usable when the current snapshot is absent', () => {
  const found = question('q', {
    answer: answer({
      read: { tables: [{ id: east, label: '배송 기록 (북부)' }] } as Answer['read'],
    }),
  });
  expect(emptyResultItems([found])[0].title).toBe('배송 기록 (북부)');
});

test('a spec table absent from recorded reads cannot label a fallback result', () => {
  const found = question('q', {
    question: 'The complete original request',
    answer: answer({
      read: { tables: [{ id: west, label: 'Other source' }] } as Answer['read'],
    }),
  });
  expect(emptyResultItems([found], snapshot())[0].title).toBe(found.question);
});

test('unknown or absent metadata retains the whole question', () => {
  const found = question('q', {
    question: 'Keep every word of this request',
    answer: answer({ spec: null }),
  });
  expect(emptyResultItems([found])[0].title).toBe(found.question);
});

test('existing source captions distinguish equal table labels without guessing from names', () => {
  const found = question();
  expect(
    emptyResultItems(
      [found],
      snapshot([table(east, '배송 기록', '동부 원본'), table(west, '배송 기록', '서부 원본')]),
    )[0].title,
  ).toBe('배송 기록 · 동부 원본');
});

test.each(['period.no_data', 'period.no_data_before'])(
  '%s stays a standalone data-availability notice',
  (code) => {
    const found = question('q', {
      answer: answer({ notes: [{ code, params: {}, text: 'No loaded data' }] }),
    });
    expect(emptyResultItems([found], snapshot())).toEqual([]);
  },
);

test('partial coverage stays outside the summary while fully covered empty results retain order', () => {
  const first = question('first');
  const last = question('last');
  const found = question('partial', {
    answer: answer({
      notes: [{ code: 'period.covered_until', params: {}, text: 'Partial coverage' }],
    }),
  });
  expect(emptyResultItems([first, found, last], snapshot()).map((item) => item.question)).toEqual([
    first,
    last,
  ]);
});

test('doubted and structurally unconfirmed results are never compacted as normal empty rows', () => {
  const current = question('doubted', {
    answer: answer({
      fallthrough: [
        {
          engine: 'queryspec',
          kind: 'doubted',
          sql: 'SELECT id FROM records',
          reason: 'Different population',
        },
      ],
    }),
  });
  const unresolved = question('unresolved', {
    answer: answer({ refusal: { code: 'review.unresolved_empty' } }),
  });
  expect(emptyResultItems([current, unresolved], snapshot())).toEqual([]);
});

test('protected and non-answered questions retain their own presentation', () => {
  const cases = [
    question('withheld', { withheld: 'source.access' }),
    question('stopping', { cancel_requested: true }),
    question('cancelled', { status: 'cancelled' }),
    question('running', { status: 'running' }),
    question('failed', { status: 'failed' }),
    question('inconsistent', { answer: answer({ status: 'not_answerable' }) }),
  ];
  expect(emptyResultItems(cases, snapshot())).toEqual([]);
});

test('only explicit empty arrays qualify, never zero, null-valued, or missing rows', () => {
  const absent = answer();
  delete (absent as Partial<Answer>).rows;
  const cases = [
    question('zero', { answer: answer({ rows: [['0']] }) }),
    question('null-cell', { answer: answer({ rows: [[null]] }) }),
    question('missing', { answer: absent }),
    question('null-rows', { answer: answer({ rows: null } as unknown as Partial<Answer>) }),
  ];
  expect(emptyResultItems(cases, snapshot())).toEqual([]);
});

test('selection and title creation do not mutate the input data', () => {
  const found = Object.freeze(question());
  const knowledge = snapshot();
  const before = JSON.stringify([found, knowledge]);
  emptyResultItems([found], knowledge);
  expect(JSON.stringify([found, knowledge])).toBe(before);
});

test('a distinct result label does not repeat the data source caption', () => {
  expect(
    emptyResultItems([question()], snapshot([table(east, '배송 기록 (동부)', '분석용 원본')]))[0]
      .title,
  ).toBe('배송 기록 (동부)');
});

test('summary labels and duplicate detection use the current display language', async () => {
  const form = (label: string) => ({
    label,
    description: '',
    synonyms: [],
    origin: 'generated' as const,
    basis: '',
    needs_review: false,
  });
  const first = { ...table(east, '동부 기록', 'East source'), i18n: { en: form('Records') } };
  const second = { ...table(west, '서부 기록', 'West source'), i18n: { en: form('Records') } };
  await i18n.changeLanguage('en');
  try {
    expect(emptyResultItems([question()], snapshot([first]))[0].title).toBe('Records');
    expect(emptyResultItems([question()], snapshot([first, second]))[0].title).toBe(
      'Records · East source',
    );
  } finally {
    await i18n.changeLanguage('ko');
  }
});

test('a leading filtered lookup value does not replace the explicitly named record subject', () => {
  const known = snapshot([table(east, '단말 해시 목록'), table(west, 'B 서비스 단말(EU)')]);
  const found = question('lookup-first', {
    question: 'B 서비스 단말(EU)의 기록과 상태는 무엇인가요? (단말 해시 목록 기준)',
    answer: answer({
      spec: {
        measures: [],
        dimensions: [
          { ...dimension(east), column: 'value' },
          dimension(west),
          { ...dimension(west), column: 'state' },
        ],
        filters: [{ table: east, column: 'value', op: 'like', value: 'prefix%' }],
        period: null,
        reason: '',
      },
      read: {
        tables: [
          { id: east, label: 'hashes' },
          { id: west, label: 'devices' },
        ],
      } as Answer['read'],
    }),
  });
  expect(emptyResultItems([found], known)[0].title).toBe('B 서비스 단말(EU)');
  // Without an explicit subject in the saved question, retain the original rule.
  expect(emptyResultItems([{ ...found, question: 'Show matching records' }], known)[0].title).toBe(
    '단말 해시 목록',
  );
});

test('an unfiltered leading output table remains the subject even if a joined table is named', () => {
  const known = snapshot([table(east, '배송 기록'), table(west, '고객')]);
  const found = question('output-first', {
    question: '고객과 배송 정보를 보여주세요',
    answer: answer({
      spec: {
        measures: [],
        dimensions: [dimension(east), dimension(west)],
        period: null,
        reason: '',
      },
    }),
  });
  expect(emptyResultItems([found], known)[0].title).toBe('배송 기록');
});

test('an explicit record source labels the result even when only related attributes are projected', () => {
  const found = question('declared-source', {
    answer: answer({
      spec: {
        measures: [],
        records_from: { table: east },
        dimensions: [dimension(west)],
        period: null,
        reason: '',
      },
      read: {
        tables: [
          { id: east, label: 'base' },
          { id: west, label: 'related' },
        ],
      } as Answer['read'],
    }),
  });
  expect(emptyResultItems([found], snapshot())[0].title).toBe('구매 요청 (동부)');
});
