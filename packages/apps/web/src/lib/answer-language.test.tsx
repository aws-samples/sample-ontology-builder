import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test } from 'vitest';
import i18n from '../i18n';
import { answerKnowledgeLanguage, answerLanguage } from './answer-language';
import { initialKnowledge, type KnowledgeSnapshot, type TextForm } from './knowledge';
import { sending, type Answer } from './questions';
import { AnswerExplorer } from '../pages/project/AnswerExplorer';
import { AnswerCard } from '../pages/project/AnswerCard';
import { CompletedCalculation } from '../pages/project/CurrentCalculation';

const form = (label: string): TextForm => ({
  label,
  description: '',
  synonyms: [],
  origin: 'generated',
  basis: '',
  needs_review: false,
});
const snapshot = {
  ...initialKnowledge('p'),
  version: 4,
  tables: [
    {
      id: 'db.invoice',
      name: 'invoice',
      label: '청구서',
      description: '',
      i18n: { en: form('Invoices'), ja: form('請求書') },
      key_columns: ['invoice_id'],
      columns: [
        {
          name: 'invoice_id',
          label: '청구서 ID',
          i18n: { en: form('Invoice ID'), ja: form('請求書ID') },
        },
        {
          name: 'invoice_date',
          label: '청구일',
          i18n: { en: form('Invoice Date'), ja: form('請求日') },
        },
      ],
    },
  ],
  metrics: [
    {
      id: 'invoice_count',
      label: '청구서 수',
      table: 'db.invoice',
      aggregation: 'count_distinct',
      target_column: 'invoice_id',
      filters: [],
      i18n: { en: form('Invoice Count'), ja: form('請求書数') },
    },
  ],
} as unknown as KnowledgeSnapshot;
const answer = {
  question: 'Invoice Count last month',
  status: 'answered',
  engine: 'queryspec',
  knowledge_version: 4,
  spec: {
    measures: [{ metric: 'invoice_count', label: '청구서 수' }],
    dimensions: [],
    period: { start: '2013-11-01', end: '2013-11-30' },
    reason: '',
  },
  sql: "SELECT count(distinct invoice_id) FROM db.invoice WHERE invoice_date >= '2013-11-01'",
  columns: ['청구서 수'],
  rows: [['7']],
  message: '',
  read: {
    knowledge_version: 4,
    tables: [{ id: 'db.invoice', label: '청구서' }],
    filters: [
      {
        table: 'db.invoice',
        column: 'invoice_date',
        column_label: '청구일',
        op: '>=',
        values: ['2013-11-01'],
      },
    ],
    joins: [],
    joins_complete: true,
    rules: [],
    periods: [],
    ratios: [],
  },
  notes: [
    {
      code: 'period.counted_to_data',
      params: {
        column: '청구일',
        newest: '2013-12-22',
        asked: 'last month',
        start: '2013-11-01',
        end: '2013-11-30',
      },
      text: '원본 안내',
    },
  ],
  elapsed_ms: {},
  scanned_bytes: 0,
} as unknown as Answer;
const question = {
  ...sending(answer.question, 'c'),
  status: 'answered' as const,
  response_language: 'en' as const,
  answer,
};

afterEach(async () => {
  await act(() => i18n.changeLanguage('ko'));
});

test.each([
  ['en', 'Invoices', 'Invoice Date', 'Invoice Count'],
  ['ja', '請求書', '請求日', '請求書数'],
] as const)(
  'saved names use %s forms while preserving the calculation',
  (language, table, date, metric) => {
    const original = structuredClone(answer);
    const displayed = answerLanguage(answer, snapshot, language);
    expect(displayed.read?.tables[0].label).toBe(table);
    expect(displayed.read?.filters[0].column_label).toBe(date);
    expect(displayed.notes[0].params.column).toBe(date);
    expect(displayed.spec?.measures[0].label).toBe(metric);
    expect(displayed.columns).toEqual([metric]);
    expect(displayed.rows).toBe(answer.rows);
    expect(displayed.sql).toBe(answer.sql);
    expect(displayed.read?.filters[0].values).toBe(answer.read?.filters[0].values);
    expect(displayed.spec?.period).toBe(answer.spec?.period);
    expect(answer).toEqual(original);
    expect(answerKnowledgeLanguage(snapshot, language)?.tables[0].label).toBe(table);
    expect(snapshot.tables[0].label).toBe('청구서');
  },
);

test('different knowledge versions and custom measure names are not substituted', () => {
  expect(answerLanguage(answer, { ...snapshot, version: 5 }, 'en')).toBe(answer);
  const custom = {
    ...answer,
    columns: ['Invoices last month'],
    spec: {
      ...answer.spec!,
      measures: [{ ...answer.spec!.measures[0], label: 'Invoices last month' }],
    },
  };
  expect(answerLanguage(custom, snapshot, 'en').columns).toEqual(custom.columns);
});

test("a note's and a refusal's knowledge names are shown in the reader's language", async () => {
  await act(() => i18n.changeLanguage('ja'));
  const source = {
    ...answer,
    notes: [
      {
        code: 'scan.all_partitions',
        params: { table: '청구서', column: '청구일', key: 'dt' },
        text: '',
      },
      { code: 'period.on', params: { column: '청구서 ID, 청구일' }, text: '' },
      { code: 'metric.read_as', params: { value: '청구서', metric: '청구서 수' }, text: '' },
      {
        code: 'period.relative',
        params: { asked: { code: 'x', params: { column: '청구일' }, text: '' } },
        text: '',
      },
      { code: 'other', params: { column: '모르는 이름' }, text: '' },
      { code: 'group.no_value', params: { column: '청구일', shown: '(값 없음)' }, text: '' },
    ],
    refusal: { code: 'spec.not_numeric', params: { column_label: '청구일', what: '청구서' } },
  } as unknown as Answer;
  const displayed = answerLanguage(source, snapshot, 'ja');
  expect(displayed.notes.map((n) => n.params)).toEqual([
    { table: '請求書', column: '請求日', key: 'dt' },
    { column: '請求書ID, 請求日' },
    // A value is the data's, whatever it equals.
    { value: '청구서', metric: '請求書数' },
    { asked: { code: 'x', params: { column: '請求日' }, text: '' } },
    { column: '모르는 이름' },
    { column: '請求日', shown: '(値なし)' },
  ]);
  expect(displayed.refusal?.params).toEqual({ column_label: '請求日', what: '청구서' });
  expect(source.notes[0].params.table).toBe('청구서');
});

test('a literal equal to a Korean field label remains a data value', () => {
  const source = {
    ...answer,
    read: { ...answer.read!, filters: [{ ...answer.read!.filters[0], values: ['청구일'] }] },
  };
  const displayed = answerLanguage(source, snapshot, 'en');
  expect(displayed.read?.filters[0].column_label).toBe('Invoice Date');
  expect(displayed.read?.filters[0].values).toEqual(['청구일']);
});

test('the card, completed filters and source diagram follow language changes', async () => {
  await i18n.changeLanguage('en');
  const { container } = render(
    <>
      <AnswerCard question={question} snapshot={snapshot} />
      <CompletedCalculation questions={[question]} snapshot={snapshot} />
      <AnswerExplorer open question={question} snapshot={snapshot} onClose={() => {}} />
    </>,
  );
  await userEvent.click(screen.getByText('Calculation basis'));
  expect(container.querySelector('.current-calculation')).toHaveTextContent(
    'Invoice Date ≥ 2013-11-01',
  );
  expect(container.querySelector('.answer-availability')).toHaveTextContent('Invoice Date');
  const explorer = screen.getByRole('complementary');
  await userEvent.click(within(explorer).getByRole('button', { name: 'Invoices · Invoices' }));
  expect(explorer).toHaveTextContent('Invoice ID');
  expect(explorer).not.toHaveTextContent('청구');
  await act(() => i18n.changeLanguage('ja'));
  expect(explorer).toHaveTextContent('請求書ID');
  expect(explorer).not.toHaveTextContent('청구');
  expect(container.querySelector('.current-calculation')).toHaveTextContent('請求日 ≥ 2013-11-01');
  expect(container.querySelector('.answer-availability')).toHaveTextContent('請求日');
});

test('a column its query named for itself alone is read by what was kept to head it', () => {
  const stored = {
    ...answer,
    engine: 'ontop',
    spec: null,
    columns: ['inv', 'cnt', '청구서 수'],
    headings: { inv: '청구서', cnt: '건수' },
  } as unknown as Answer;
  // Whatever knowledge is in hand: that of its version, of another, or none yet.
  for (const known of [snapshot, { ...snapshot, version: 5 }, undefined]) {
    const read = answerLanguage(stored, known, 'ko');
    expect(read.columns).toEqual(['청구서', '건수', '청구서 수']);
    expect(answerLanguage(read, known, 'ko').columns).toEqual(read.columns);
  }
  expect(stored.columns).toEqual(['inv', 'cnt', '청구서 수']);
  expect(answerLanguage({ ...stored, headings: undefined }, undefined).columns).toEqual(
    stored.columns,
  );
});
