import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { Question } from '../../lib/questions';
import { AnswerDesk } from './AnswerDesk';

const snapshot = {
  version: 4,
  tables: [
    {
      id: 'dw.purchases',
      name: 'purchases',
      label: '구매',
      columns: [
        { name: 'country', label: '국가', role: 'code', excludes_rows_when: null },
        { name: 'amount', label: '금액', role: 'measure', excludes_rows_when: null },
        { name: 'test_yn', label: '테스트 여부', role: 'code', excludes_rows_when: 'Y' },
      ],
    },
  ],
  joins: [],
  metrics: [],
} as unknown as KnowledgeSnapshot;

const question = {
  id: 'q1',
  question: '채널별 매출',
  status: 'answered',
  answer: {
    question: '채널별 매출',
    status: 'answered',
    spec: {
      measures: [{ metric: 'dw.purchases.revenue', label: '매출', divide_by: null }],
      dimensions: [{ table: 'dw.purchases', column: 'channel', label: '채널', time_grain: null }],
      period: { start: '2026-07-01', end: '2026-07-31' },
      reason: '',
    },
    sql: 'SELECT 1',
    columns: ['채널', '매출'],
    rows: [
      ['ads', '10'],
      ['organic', '200'],
      ['store', '35'],
    ],
    notes: [],
    message: '',
    clarification: null,
    knowledge_version: 4,
    elapsed_ms: {},
    scanned_bytes: 0,
  },
} as unknown as Question;

test('an answer on the desk sorts, suggests what to ask next from the knowledge, and says its basis', async () => {
  const asked = vi.fn();
  render(
    <AnswerDesk
      answered={[question]}
      picked={question}
      snapshot={snapshot}
      onPick={() => {}}
      onAsk={asked}
      onOpenKnowledge={() => {}}
    />,
  );
  const cells = () =>
    within(screen.getByRole('table'))
      .getAllByRole('row')
      .slice(1)
      .map((r) => r.textContent);
  await userEvent.click(screen.getByRole('button', { name: '매출로 정렬' }));
  expect(cells()).toEqual(['organic200', 'store35', 'ads10']);

  await userEvent.click(screen.getByRole('tab', { name: '이어서' }));
  // A code the answer did not break down by; the rule column too is a code.
  await userEvent.click(screen.getByRole('button', { name: /국가별로 나눠서 보여줘/ }));
  expect(asked).toHaveBeenCalledWith('국가별로 나눠서 보여줘');
  expect(screen.getByRole('button', { name: /직전 같은 기간과 비교해줘/ })).toBeInTheDocument();

  await userEvent.click(screen.getByRole('tab', { name: '근거' }));
  expect(screen.getByText('구매')).toBeInTheDocument();
  expect(screen.getByText('테스트 여부 = Y')).toBeInTheDocument();
});

test("the desk is not there until an answer's data is on its way, and then says only that", () => {
  const props = {
    answered: [],
    picked: undefined,
    snapshot,
    onPick: () => {},
    onAsk: () => {},
    onOpenKnowledge: () => {},
  };
  const { rerender } = render(<AnswerDesk {...props} />);
  expect(screen.queryByRole('complementary')).toBeNull();
  rerender(<AnswerDesk {...props} waiting />);
  expect(screen.getByRole('status')).toHaveTextContent('답을 가져오는 중');
});

test('the answer just asked for comes onto the desk by its data, marked as just come', async () => {
  const props = { snapshot, onPick: () => {}, onAsk: () => {}, onOpenKnowledge: () => {} };
  const next = { ...question, id: 'q2', question: '국가별 매출' } as Question;
  const { rerender } = render(<AnswerDesk {...props} answered={[question]} picked={question} />);
  await userEvent.click(screen.getByRole('tab', { name: '이어서' }));

  rerender(<AnswerDesk {...props} answered={[question, next]} picked={next} arrived />);
  const desk = screen.getByRole('complementary');
  expect(desk).toHaveAttribute('data-arrived');
  expect(within(desk).getByRole('tab', { name: '데이터' })).toHaveAttribute(
    'aria-selected',
    'true',
  );
});
