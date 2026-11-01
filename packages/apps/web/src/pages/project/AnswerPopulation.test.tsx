import { act, render, screen } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import i18n from '../../i18n';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { Answer, Question } from '../../lib/questions';
import { outcomeOfAnswer } from '../../lib/answer-quality';
import { relatedRecordsPopulation } from '../../lib/answer-population';
import { AnswerCard } from './AnswerCard';
import { AnswerPopulation } from './AnswerPopulation';
import { emptyResultItems } from './result-summary';

const child = `table_${'a'.repeat(32)}`;
const parent = `table_${'b'.repeat(32)}`;
const population = {
  kind: 'related_records_only' as const,
  rows_from: { id: child, label: '단말 업로드 이력' },
  containing_records: { id: parent, label: '기기 원장' },
};
const answer = (over: Partial<Answer> = {}): Answer => ({
  question: 'Find the device records',
  status: 'answered',
  engine: 'direct',
  spec: null,
  sql: 'SELECT device_id, state FROM upload_records',
  columns: ['기기', '상태'],
  rows: [['device-1', 'APPROVED']],
  notes: [],
  message: '',
  clarification: null,
  knowledge_version: 3,
  elapsed_ms: {},
  scanned_bytes: 0,
  read: {
    knowledge_version: 3,
    tables: [population.rows_from, population.containing_records],
    joins: [],
    joins_complete: true,
    rules: [],
    periods: [],
    filters: [],
    ratios: [],
    population,
  },
  ...over,
});
const question = (value: Answer, over: Partial<Question> = {}): Question => ({
  id: 'query',
  conversation_id: 'conversation',
  question: value.question,
  asked_at: '2026-11-01T00:00:00Z',
  finished_at: '2026-11-01T00:00:01Z',
  status: 'answered',
  answer: value,
  error: '',
  term_answer: null,
  knowledge_added: null,
  ...over,
});
const scopeText =
  '단말 업로드 이력 기록을 기준으로 조회했습니다. 해당 기록이 없는 기기 원장 항목은 결과에 포함되지 않습니다.';
const emptyText =
  '일치하는 단말 업로드 이력 기록이 없습니다. 기기 원장 자체의 기록 유무는 이 조회로 확인할 수 없습니다.';
afterEach(async () => {
  vi.unstubAllGlobals();
  await act(() => i18n.changeLanguage('ko'));
});

test('a nonempty answer shows its restricted population without turning a scope fact into review uncertainty', () => {
  const value = answer();
  const q = question(value);
  const fetch = vi.fn();
  vi.stubGlobal('fetch', fetch);
  const { container } = render(<AnswerCard question={q} />);
  expect(screen.getByRole('note', { name: '조회 대상' })).toHaveTextContent(scopeText);
  expect(screen.getByText('device-1')).toBeVisible();
  expect(screen.getByText('APPROVED')).toBeVisible();
  expect(container.querySelector('.answer-review-details')).toBeNull();
  expect(outcomeOfAnswer(value)).toBe('answered');
  expect(q.status).toBe('answered');
  expect(fetch).not.toHaveBeenCalled();
});

test('a confirmed empty child query cannot imply the containing ledger has no record', () => {
  const value = answer({ rows: [] });
  const q = question(value);
  render(<AnswerCard question={q} />);
  expect(screen.getByRole('note')).toHaveTextContent(emptyText);
  expect(screen.queryByText('선택한 조회 범위에서 일치하는 기록이 없습니다.')).toBeNull();
  expect(screen.queryByText(/조회 결과를 확정하지 못했습니다/)).toBeNull();
  expect(outcomeOfAnswer(value)).toBe('empty');
  const ordinary = question(
    { ...value, read: { ...value.read!, population: undefined } },
    { id: 'ordinary' },
  );
  expect(emptyResultItems([q, ordinary]).map((item) => item.question.id)).toEqual(['ordinary']);
});

test('a review doubt remains separate and never becomes a definite no-child-record assertion', () => {
  const value = answer({
    rows: [],
    fallthrough: [
      {
        engine: 'direct',
        kind: 'doubted',
        reason: 'The projection needs review',
        sql: 'SELECT device_id, state FROM upload_records',
      },
    ],
  });
  render(<AnswerCard question={question(value)} />);
  expect(screen.getByRole('note')).toHaveTextContent(scopeText);
  expect(screen.getByText(/조회 결과를 확정하지 못했습니다/)).toBeVisible();
  expect(screen.queryByText(emptyText)).toBeNull();
  expect(outcomeOfAnswer(value)).toBe('unconfirmed');
});

test('unavailable periods keep their availability explanation and do not claim there are no child records', () => {
  const value = answer({
    rows: [],
    notes: [{ code: 'period.no_data', params: {}, text: '조회 기간의 자료가 없습니다.' }],
  });
  render(<AnswerCard question={question(value)} />);
  expect(screen.getByRole('note')).toHaveTextContent(scopeText);
  expect(screen.queryByText(emptyText)).toBeNull();
  expect(screen.queryByText('선택한 조회 범위에서 일치하는 기록이 없습니다.')).toBeNull();
});

test('withheld records never reveal population labels and unfinished or failed queries do not display the fact', () => {
  const { rerender } = render(
    <AnswerCard question={question(answer(), { withheld: 'access.narrowed' })} />,
  );
  expect(screen.queryByRole('note')).toBeNull();
  expect(screen.queryByText(/단말 업로드 이력/)).toBeNull();
  rerender(<AnswerCard question={question(answer(), { status: 'running' })} />);
  expect(screen.queryByRole('note')).toBeNull();
  rerender(<AnswerCard question={question(answer(), { status: 'failed', error: 'Failed' })} />);
  expect(screen.queryByRole('note')).toBeNull();
});

test('unknown population kinds retain the ordinary result behavior', () => {
  const value = answer({
    rows: [],
    read: {
      ...answer().read!,
      population: { ...population, kind: 'future' } as unknown as typeof population,
    },
  });
  render(<AnswerCard question={question(value)} />);
  expect(relatedRecordsPopulation(value)).toBeUndefined();
  expect(screen.queryByRole('note')).toBeNull();
  expect(screen.getByText('선택한 조회 범위에서 일치하는 기록이 없습니다.')).toBeVisible();
  expect(emptyResultItems([question(value)])).toHaveLength(1);
});

test.each([
  [
    'en',
    'Upload history',
    'Device ledger',
    'This query starts from Upload history records. Device ledger items without those records are not included.',
  ],
  [
    'ja',
    'アップロード履歴',
    '機器台帳',
    'アップロード履歴の記録を基準に照会しました。その記録がない機器台帳の項目は結果に含まれません。',
  ],
] as const)(
  'the %s notice uses available localized labels without translation calls',
  async (language, childLabel, parentLabel, text) => {
    await act(() => i18n.changeLanguage(language));
    const snapshot = {
      tables: [
        {
          id: child,
          label: '단말 업로드 이력',
          i18n: { [language]: { label: childLabel, description: '', synonyms: [] } },
        },
        {
          id: parent,
          label: '기기 원장',
          i18n: { [language]: { label: parentLabel, description: '', synonyms: [] } },
        },
      ],
      metrics: [],
      code_domains: [],
      joins: [],
      terms: [],
    } as unknown as KnowledgeSnapshot;
    const fetch = vi.fn();
    vi.stubGlobal('fetch', fetch);
    const { container } = render(<AnswerPopulation answer={answer()} snapshot={snapshot} />);
    expect(screen.getByRole('note')).toHaveTextContent(text);
    expect(container.textContent).not.toContain(child);
    expect(container.textContent).not.toContain(parent);
    expect(fetch).not.toHaveBeenCalled();
  },
);

test('missing labels use neutral localized wording instead of opaque identifiers', () => {
  const value = answer({
    read: {
      ...answer().read!,
      population: {
        ...population,
        rows_from: { id: child, label: '' },
        containing_records: { id: parent, label: '' },
      },
    },
  });
  const { container } = render(<AnswerPopulation answer={value} />);
  expect(screen.getByRole('note')).toHaveTextContent(
    '관련 데이터 기록을 기준으로 조회했습니다. 해당 기록이 없는 상위 데이터 항목은 결과에 포함되지 않습니다.',
  );
  expect(container.textContent).not.toContain('table_');
});

test('a required child identifier lookup without population metadata keeps ordinary empty semantics', () => {
  const value = answer({
    question: 'Find devices by their saved serial hash',
    rows: [],
    sql: 'SELECT device.id FROM serial_hashes h JOIN devices device ON h.parent_id = device.id WHERE h.hash LIKE ?',
    read: { ...answer().read!, population: undefined },
  });
  const q = question(value);
  render(<AnswerCard question={q} />);
  expect(screen.queryByRole('note')).toBeNull();
  expect(screen.getByText('선택한 조회 범위에서 일치하는 기록이 없습니다.')).toBeVisible();
  expect(screen.queryByText(/자체의 기록 유무/)).toBeNull();
  expect(emptyResultItems([q]).map((item) => item.question.id)).toEqual([q.id]);
});
