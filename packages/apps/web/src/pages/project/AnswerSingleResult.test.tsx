import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test } from 'vitest';
import { initialKnowledge, type KnowledgeSnapshot } from '../../lib/knowledge';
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
        params: {
          start: '2023-06-01',
          end: '2023-06-30',
          newest: '2023-06-30',
          column: '결제 일시',
          asked: '지난달',
        },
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
  await userEvent.click(screen.getByRole('button', { name: '이 결과의 기준' }));
  expect(
    within(container.querySelector('[data-page="context"]') as HTMLElement).getByText(
      /데이터의 최신 결제 일시/,
    ),
  ).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '결제' }));
  expect(screen.getByLabelText('선택한 지식')).toHaveTextContent('결제');
  await userEvent.click(screen.getByRole('button', { name: '돌아가기 · 이 결과의 기준' }));
  await userEvent.click(screen.getByRole('button', { name: '돌아가기 · 한눈에 보기' }));
  await userEvent.click(within(board).getByRole('button', { name: '결제 건수 · 714 선택' }));
  expect(screen.getByLabelText('선택한 결과')).toHaveTextContent('714');
  await userEvent.click(screen.getByRole('button', { name: '돌아가기 · 한눈에 보기' }));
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
  expect(board).not.toHaveTextContent('714');
  expect(within(board).getByRole('button', { name: '결제 건수 · 714 선택' })).toBeVisible();
  expect(board).not.toHaveTextContent('2026-10-01');
  expect(container.querySelector('.answer-single-scope')).toBeNull();
  expect(container.querySelector('.answer-single-operation')).toBeNull();
});

test('a saved metric shows its filter and counted field, with source structure instead of repeated prose', async () => {
  const filtered = {
    ...question,
    answer: {
      ...question.answer!,
      notes: [],
      spec: {
        ...question.answer!.spec!,
        measures: [{ metric: 'paid', label: '결제 건수', divide_by: null }],
        period: null,
      },
    },
  };
  const snapshot = {
    ...initialKnowledge('p'),
    version: 9,
    tables: [
      {
        id: 'payment',
        label: '결제',
        description: '결제 기록의 원문 설명입니다.',
        key_columns: ['id'],
        columns: [
          { name: 'id', label: '결제 ID' },
          { name: 'completed', label: '결제 완료' },
          { name: 'memo', label: '메모' },
        ],
      },
    ],
    metrics: [
      {
        id: 'paid',
        table: 'payment',
        aggregation: 'count_distinct',
        target_column: 'id',
        filters: [{ column: 'completed', op: '=', value: 'true' }],
      },
    ],
  } as unknown as KnowledgeSnapshot;
  const { rerender } = render(
    <AnswerExplorer open question={filtered} snapshot={snapshot} onClose={() => {}} />,
  );
  const board = screen.getByRole('region', { name: '답변 보드' });
  expect(board).not.toHaveTextContent('714');
  expect(within(board).getByLabelText('조건')).toHaveTextContent('결제 완료=true');
  expect(board).toHaveTextContent('결제 ID');
  expect(board).toHaveTextContent('중복 제거 후 세기');
  await userEvent.click(within(board).getByRole('button', { name: '결제 · 결제' }));
  const diagram = screen.getByLabelText('선택한 지식');
  const fields = within(diagram).getByRole('list', { name: '자료의 항목' });
  expect(fields).toHaveTextContent('결제 ID집계 대상');
  expect(fields).toHaveTextContent('결제 완료조건');
  expect(within(diagram).getByText('메모')).not.toBeVisible();
  expect(within(diagram).getByText('결제 기록의 원문 설명입니다.')).not.toBeVisible();
  await userEvent.click(within(diagram).getByText('다른 항목 1개'));
  expect(within(diagram).getByText('메모')).toBeVisible();
  await userEvent.click(within(diagram).getByText('원문 설명'));
  expect(within(diagram).getByText('결제 기록의 원문 설명입니다.')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '돌아가기 · 한눈에 보기' }));
  await userEvent.click(within(board).getByRole('button', { name: '결제 건수 · 714 선택' }));
  expect(screen.getByLabelText('선택한 결과')).toHaveTextContent('714');
  await userEvent.click(screen.getByRole('button', { name: '돌아가기 · 한눈에 보기' }));
  rerender(
    <AnswerExplorer
      open
      question={filtered}
      snapshot={{ ...snapshot, version: 10 }}
      onClose={() => {}}
    />,
  );
  expect(within(board).queryByLabelText('조건')).toBeNull();
  expect(board).not.toHaveTextContent('결제 ID');
});
