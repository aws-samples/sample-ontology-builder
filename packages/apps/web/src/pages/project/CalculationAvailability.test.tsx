import { CalculationAvailability } from './CalculationAvailability';
import { cleanup, render } from '@testing-library/react';
import { afterEach, expect, test } from 'vitest';
import i18n from '../../i18n';
import type { Note } from '../../lib/notes';
import type { Answer, Question } from '../../lib/questions';
import { AnswerCard } from './AnswerCard';
import { CalculationResult } from './CalculationResult';
import { CalculationPreview } from './CalculationPreview';

afterEach(async () => {
  cleanup();
  await i18n.changeLanguage('ko');
});

// Synthetic display fixture: it does not identify the screenshot's stored query.
const unavailable: Note = {
  code: 'period.no_data',
  params: { start: '2026-10-01', end: '2026-10-31', newest: '2023-06-30' },
  text: '요청 기간에는 데이터가 없습니다.',
};
const basis: Note = {
  code: 'period.counted_to_data',
  params: {
    column: '결제일',
    newest: '2023-06-30',
    asked: { code: 'relative.last_month', params: {}, text: '지난달' },
    start: '2023-06-01',
    end: '2023-06-30',
  },
  text: '기록된 재집계 기간입니다.',
};
const clock: Note = {
  ...basis,
  code: 'period.data_clock',
  params: { ...basis.params, figure: '결제 건수 0' },
};

function result(value: string | null, notes: Note[]): Answer {
  return {
    question: '지난달 결제 건수',
    status: 'answered',
    engine: 'queryspec',
    spec: null,
    sql: 'SELECT COUNT(*) AS payments FROM fixture',
    columns: ['결제 건수'],
    column_types: ['bigint'],
    rows: [[value]],
    notes,
    message: '',
    clarification: null,
    knowledge_version: 1,
    elapsed_ms: {},
    scanned_bytes: 0,
  };
}

function question(answer: Answer): Question {
  return {
    id: 'q',
    conversation_id: 'c',
    question: answer.question,
    status: 'answered',
    asked_at: '2026-11-08T00:00:00Z',
    finished_at: '2026-11-08T00:00:01Z',
    answer,
    error: '',
    term_answer: null,
    knowledge_added: null,
  };
}

function display(answer: Answer, mode: 'preview' | 'final') {
  const current = question(answer);
  return render(
    mode === 'final' ? (
      <AnswerCard question={current} />
    ) : (
      <CalculationPreview
        question={{
          ...current,
          status: 'running',
          answer: null,
          calculation_preview: {
            id: 'preview',
            revision: 2,
            created_at: current.asked_at,
            observed_at: current.asked_at,
            expires_at: '2026-11-08T00:05:00Z',
            answer,
          },
        }}
      />
    ),
  );
}

test.each(['preview', 'final'] as const)(
  '%s shows the recorded recount period beside its value without opening notes',
  (mode) => {
    const answer = result('714', [unavailable, basis, clock]);
    const original = structuredClone(answer);
    const { container } = display(answer, mode);
    const notice = container.querySelector('.answer-availability')!;
    expect(notice).toHaveTextContent('2026-10-01~2026-10-31');
    expect(notice).toHaveTextContent('2023-06-01~2023-06-30');
    expect(notice).toHaveTextContent('데이터의 최신 결제일');
    expect(notice.querySelectorAll('p')).toHaveLength(2);
    expect(container.querySelector('.answer-figure strong')).toHaveTextContent('714');
    expect(answer).toEqual(original);
  },
);

test.each([
  ['preview', basis],
  ['final', basis],
  ['preview', clock],
  ['final', clock],
] as const)('%s retains a real zero with the explicit %s recount', (mode, note) => {
  const { container } = display(result('0', [unavailable, note]), mode);
  expect(container.querySelector('.answer-availability')).toHaveTextContent(
    '2023-06-01~2023-06-30',
  );
  expect(container.querySelector('.answer-figure strong')).toHaveTextContent('0');
});

test.each([
  ['preview', '0'],
  ['final', '0'],
  ['preview', null],
  ['final', null],
] as const)('%s keeps unavailable %s hidden without a recorded recount', (mode, value) => {
  const { container } = display(result(value, [unavailable]), mode);
  expect(container.querySelector('.answer-availability')).toHaveTextContent('2026-10-01');
  expect(container.querySelector('.answer-figure strong')).toBeNull();
});

test('incomplete metadata and explanatory text cannot establish a recount period', () => {
  const answer = result('0', [
    unavailable,
    { ...basis, params: { ...basis.params, start: '' } },
    { code: 'text', params: { text: '2023-06-01~2023-06-30으로 다시 셌습니다.' }, text: '' },
  ]);
  const { container } = display(answer, 'final');
  expect(container.querySelector('.answer-figure strong')).toBeNull();
  expect(container.querySelector('.answer-availability')).not.toHaveTextContent('2023-06-01');
});

test('a no-data note does not discard another measure that has a known value', () => {
  const answer: Answer = {
    ...result(null, [unavailable]),
    columns: ['요청 기간', '이전 기간'],
    column_types: ['bigint', 'bigint'],
    column_schema: { version: 1, columns: [{ role: 'measure' }, { role: 'measure' }] },
    rows: [[null, '714']],
  };
  const { container } = render(
    <>
      <CalculationAvailability answer={answer} />
      <CalculationResult answer={answer} />
    </>,
  );
  expect(container).toHaveTextContent('714');
  expect(container.querySelector('.answer-availability')).toHaveTextContent('2026-10-01');
});

test.each([
  ['en', 'Counted for last month'],
  ['ja', 'データの最新の'],
] as const)(
  'the recorded recount basis uses the existing %s note translation',
  async (language, text) => {
    await i18n.changeLanguage(language);
    const { container } = display(result('0', [unavailable, basis]), 'preview');
    const notice = container.querySelector('.answer-availability')!;
    expect(notice).toHaveTextContent(text);
    expect(notice).toHaveTextContent('2023-06-01~2023-06-30');
    expect(container.querySelector('.answer-figure strong')).toHaveTextContent('0');
  },
);
