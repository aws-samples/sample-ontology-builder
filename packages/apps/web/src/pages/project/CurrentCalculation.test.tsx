import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { sending, type Question } from '../../lib/questions';
import { CompletedCalculation, CurrentCalculation } from './CurrentCalculation';

const question: Question = {
  ...sending('최근 7일 일별 총 매출', 'conversation'),
  status: 'not_answerable',
  response_language: 'ko',
  answer: {
    question: '최근 7일 일별 총 매출',
    status: 'not_answerable',
    engine: 'queryspec',
    spec: {
      measures: [{ metric: 'revenue', label: '총 매출', divide_by: null }],
      dimensions: [
        { table: 'invoices', column: 'invoice_date', label: '청구일', time_grain: 'day' },
      ],
      period: { start: '2026-11-06', end: '2026-11-12' },
      reason: '',
    },
    sql: 'SELECT total FROM invoices',
    rows: [],
    columns: [],
    message: '요청 기간에는 데이터가 없습니다.',
    notes: [],
    clarification: null,
    knowledge_version: 1,
    elapsed_ms: {},
    scanned_bytes: 0,
  },
};

test.each([false, true])(
  'completion preserves the chosen expansion state (folded: %s)',
  async (folded) => {
    const plans = [
      {
        question_id: 'calculation',
        measures: ['총 매출'],
        groups: ['청구일'],
        filters: [],
        relationships: [],
        period: '2026-11-06 ~ 2026-11-12',
      },
    ];
    const { container, rerender } = render(<CurrentCalculation plans={plans} />);
    expect(container.querySelector('details')).toHaveAttribute('open');
    if (folded) await userEvent.click(screen.getByText('계산 기준'));
    const panel = container.querySelector('details');
    rerender(<CurrentCalculation plans={plans} completed />);
    expect(container.querySelector('details')).toBe(panel);
    if (folded) expect(panel).not.toHaveAttribute('open');
    else expect(panel).toHaveAttribute('open');
  },
);

test('the completed basis is folded and follows stored values, including a recounted period', async () => {
  const { container, rerender } = render(<CompletedCalculation questions={[question]} />);
  expect(container.querySelector('details')).not.toHaveAttribute('open');
  await userEvent.click(screen.getByText('계산 기준'));
  expect(screen.getByText('총 매출')).toBeVisible();
  expect(screen.getByText('청구일')).toBeVisible();
  expect(screen.getByText('2026-11-06 ~ 2026-11-12')).toBeVisible();
  rerender(
    <CompletedCalculation
      questions={[
        {
          ...question,
          answer: {
            ...question.answer!,
            notes: [
              {
                code: 'period.counted_to_data',
                params: { start: '2013-12-16', end: '2013-12-22' },
                text: '',
              },
            ],
          },
        },
      ]}
    />,
  );
  expect(screen.getByText('2013-12-16 ~ 2013-12-22')).toBeVisible();
  expect(screen.queryByText('2026-11-06 ~ 2026-11-12')).toBeNull();
});

test.each([
  { withheld: 'access.narrowed' },
  { cancel_requested: true },
  { status: 'running' as const },
  { answer: { ...question.answer!, engine: 'direct' as const } },
])('unavailable or superseded calculation metadata is not retained: %j', (patch) => {
  const { container, rerender } = render(<CompletedCalculation questions={[question]} />);
  expect(container.querySelector('details')).not.toBeNull();
  rerender(<CompletedCalculation questions={[{ ...question, ...patch }]} />);
  expect(container).toBeEmptyDOMElement();
});
