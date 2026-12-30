import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { AnswerRead } from '../../lib/answer-basis';
import { sending, type Question } from '../../lib/questions';
import { CompletedCalculation, CurrentCalculation, type PlanHeading } from './CurrentCalculation';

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

const plan = {
  question_id: 'calculation',
  measures: ['총 매출'],
  groups: ['청구일'],
  filters: [] as string[],
  relationships: [],
  period: '2026-11-06 ~ 2026-11-12',
};

test.each([
  ['left alone, it folds', 0, false],
  ['folded by its reader, it stays folded', 1, false],
  ['opened again by its reader, it stays open', 2, true],
])('under the first result, %s', async (_, presses, open) => {
  const { container, rerender } = render(<CurrentCalculation plans={[plan]} />);
  const panel = container.querySelector('details')!;
  expect(panel.open).toBe(true);
  for (let i = 0; i < presses; i++) await userEvent.click(screen.getByText('계산 기준'));
  rerender(<CurrentCalculation plans={[plan]} folds />);
  expect(container.querySelector('details')).toBe(panel);
  expect(panel.open).toBe(open);
  // Nor does the end of the work change what its reader chose.
  rerender(<CurrentCalculation plans={[plan]} completed />);
  expect(container.querySelector('details')).toBe(panel);
  expect(panel.open).toBe(open);
});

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

test('folded it says when and under which conditions, opened all of it, in plain words', async () => {
  const kept = (column: string, column_label: string, op: string, ...values: string[]) => ({
    table: 'invoices',
    column,
    column_label,
    op,
    values,
  });
  const read: AnswerRead = {
    tables: [{ id: 'invoices', label: '청구' }],
    joins: [],
    joins_complete: true,
    filters: [
      // The period's own dates, two conditions of the metric, and one no person can read.
      kept('invoice_date', '청구일', '>=', '2026-11-06 00:00:00'),
      kept('invoice_date', '청구일', '<', '2026-11-13 00:00:00'),
      kept('status', '상태', '<>', '취소'),
      kept('customer', '고객', 'is not null'),
      kept('src_flag', 'src_flag', '=', 'X'),
    ],
    rules: [],
    periods: [],
    ratios: [],
    knowledge_version: 1,
  };
  const { container } = render(
    <CompletedCalculation questions={[{ ...question, answer: { ...question.answer!, read } }]} />,
  );
  const summary = container.querySelector('summary')!;
  expect(summary).toHaveTextContent(
    /^계산 기준2026-11-06 ~ 2026-11-12 · 상태 ≠ 취소 · 고객: 값 있음$/,
  );
  await userEvent.click(screen.getByText('계산 기준'));
  expect(summary).toHaveTextContent(/^계산 기준$/);
  expect(screen.getByText('상태 ≠ 취소 · 고객: 값 있음')).toBeVisible();
  expect(screen.getByText('2026-11-06 ~ 2026-11-12')).toBeVisible();
  expect(container).not.toHaveTextContent('00:00');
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

/** What the folded line says of these. */
function folded(
  plans: (typeof plan)[],
  more: {
    running?: ReadonlySet<string>;
    of?: number;
    headings?: ReadonlyMap<string, PlanHeading>;
  } = {},
): string {
  const { container, unmount } = render(<CurrentCalculation plans={plans} folds {...more} />);
  const said = container.querySelector('.current-calculation-folded')?.textContent ?? '';
  unmount();
  return said;
}
const held = (id: string, filters: string[], period = '') => ({
  ...plan,
  question_id: id,
  filters,
  period,
});

test('folded, several results are told by what all of them share, and by how much is their own', () => {
  const [late, twice] = ['지연 이력 = 있음', '지연 반복 점수 > 1.5'];
  expect(folded([held('a', [late, twice]), held('b', [late, twice])])).toBe(`${late} · ${twice}`);
  expect(folded([held('a', [late, twice]), held('b', [late])])).toBe(
    `${late} · 일부 결과에만 있는 조건 1개`,
  );
  expect(folded([held('a', [late], '2026-01'), held('b', [late], '2026-02')])).toBe(
    `결과마다 다른 기간 · ${late}`,
  );
  // One it knows nothing of is not said to be held to the same.
  expect(folded([held('a', [late]), held('b', [late])], { of: 3 })).toBe(`결과 2개 · ${late}`);
  // Which they are is said by the numbers they have in the report, as far as those are few.
  const ids = ['a', 'b', 'c', 'd', 'e', 'f'];
  const headings = new Map(ids.map((id, i) => [id, { place: `0${i + 1}` }]));
  const some = (n: number) => ids.slice(0, n).map((id) => held(id, [late]));
  expect(folded(some(2), { of: 6, headings })).toBe(`결과 01·02 · ${late}`);
  expect(folded(some(5), { of: 6, headings })).toBe(`결과 5개 · ${late}`);
  expect(folded(some(6), { of: 6, headings })).toBe(late);
  // More conditions, or longer ones, than a line has room for are counted.
  const long = `상품: ${'가방, '.repeat(20)}`;
  expect(folded([held('a', ['가 = 1', '나 = 2', '다 = 3', '라 = 4', long])])).toBe(
    '가 = 1 · 나 = 2 · 다 = 3 · 외 2개',
  );
  expect(folded([held('a', [long])])).toBe('조건 1개');
});

test('one still being calculated is not compared with those that have ended', () => {
  // It tells its conditions by the names of the defaults it keeps to, not as they were run.
  const ended = held('a', ['상태 = 배송 완료']);
  const under = held('b', ['마친 배송']);
  expect(folded([ended, under], { running: new Set(['b']), of: 2 })).toBe(
    '결과 1개 · 상태 = 배송 완료',
  );
  expect(folded([under], { running: new Set(['b']) })).toBe('마친 배송');
});

test('each result is told apart by its number and title, and one under way says so', () => {
  const { container } = render(
    <CurrentCalculation
      plans={[held('a', []), held('b', [])]}
      headings={
        new Map([
          ['a', { place: '01', text: '주요 수치' }],
          ['b', { place: '02' }],
        ])
      }
      running={new Set(['b'])}
    />,
  );
  expect(
    [...container.querySelectorAll('.current-calculation-part > p')].map((p) => p.textContent),
  ).toEqual(['01주요 수치', '02계산 중']);
});
