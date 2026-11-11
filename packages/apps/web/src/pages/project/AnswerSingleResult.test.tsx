import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test } from 'vitest';
import type { Question } from '../../lib/questions';
import { AnswerExplorer } from './AnswerExplorer';

const question = {
  id: 'single-result',
  question: '지난달 결제 건수',
  status: 'answered',
  answer: {
    status: 'answered',
    question: '지난달 결제 건수',
    knowledge_version: 9,
    engine: 'queryspec',
    spec: {
      measures: [{ metric: null, table: 'payment', label: '결제 건수', aggregation: 'count' }],
      dimensions: [],
      period: { start: '2026-10-01', end: '2026-10-31' },
    },
    columns: ['결제 건수'],
    column_types: ['bigint'],
    column_schema: { version: 1, columns: [{ role: 'measure' }] },
    rows: [['714']],
    notes: [
      {
        code: 'period.no_data',
        params: { start: '2026-10-01', end: '2026-10-31', newest: '2023-06-30' },
        text: '',
      },
      {
        code: 'period.counted_to_data',
        params: { start: '2023-06-01', end: '2023-06-30', newest: '2023-06-30' },
        text: '',
      },
    ],
    read: {
      knowledge_version: 9,
      tables: [{ id: 'payment', label: '결제' }],
      joins: [],
      joins_complete: true,
      filters: [],
      periods: [],
      rules: [],
    },
    elapsed_ms: {},
    sql: '',
    message: '',
    scanned_bytes: 0,
  },
} as unknown as Question;

test('a single result separates the requested empty period from the recorded recount scope', async () => {
  const { container } = render(<AnswerExplorer open question={question} onClose={() => {}} />);
  const board = screen.getByRole('region', { name: '답변 보드' });
  expect(container.querySelector('.answer-board-scene')).toBeNull();
  expect(container.querySelector('.answer-single-request')).toHaveTextContent('2026-10-01');
  expect(container.querySelector('.answer-single-request')).toHaveTextContent('데이터 없음');
  expect(container.querySelector('.answer-single-period')).toHaveTextContent('2023-06-01');
  expect(container.querySelector('.answer-single-period')).not.toHaveTextContent('2026-10-01');
  expect(container.querySelector('.answer-single-operation')).toHaveTextContent('행 수');
  await userEvent.click(within(board).getByRole('button', { name: '결제 · 결제' }));
  expect(screen.getByLabelText('선택한 지식')).toHaveTextContent('결제');
  await userEvent.click(within(board).getByRole('button', { name: '결제 건수 · 714 선택' }));
  expect(screen.getByLabelText('선택한 결과')).toHaveTextContent('714');
  await userEvent.click(within(board).getByRole('button', { name: '표로 보기' }));
  expect(screen.getByRole('region', { name: '결과' })).toHaveTextContent('714');
  expect(screen.getByRole('heading', { name: '결과' })).toBeVisible();
});

test('an unrecorded scope does not turn an intended period into an executed filter', () => {
  const unrecorded = {
    ...question,
    answer: { ...question.answer!, read: null, notes: [], engine: 'direct' as const },
  };
  const { container } = render(<AnswerExplorer open question={unrecorded} onClose={() => {}} />);
  const board = screen.getByRole('region', { name: '답변 보드' });
  expect(board).toHaveTextContent('714');
  expect(board).not.toHaveTextContent('2026-10-01');
  expect(container.querySelector('.answer-single-scope')).toBeNull();
  expect(container.querySelector('.answer-single-operation')).toBeNull();
});
