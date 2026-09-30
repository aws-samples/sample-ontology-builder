import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { Question } from '../../lib/questions';
import { AnswerDesk } from './AnswerDesk';
import { waitUntil } from '../../test-wait';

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

test('the desk writes keys as they came, sorts them as words, and exports what no spreadsheet runs', async () => {
  const keyed = {
    ...question,
    answer: {
      ...question.answer!,
      spec: {
        ...question.answer!.spec!,
        dimensions: [
          { table: 'dw.purchases', column: 'month_key', label: '월', time_grain: null },
          { table: 'dw.purchases', column: 'store', label: '매장', time_grain: null },
        ],
      },
      columns: ['월', '매장', '매출'],
      rows: [
        ['202607', '=cmd()', '-5'],
        ['202606', '001', '1234567'],
        ['202610', '10', null],
      ],
    },
  } as unknown as Question;
  let exported = '';
  vi.spyOn(URL, 'createObjectURL').mockImplementation((blob) => {
    // Read as bytes: Blob.text() would drop the byte-order mark Excel needs.
    void (blob as Blob)
      .arrayBuffer()
      .then((bytes) => (exported = new TextDecoder('utf-8', { ignoreBOM: true }).decode(bytes)));
    return 'blob:x';
  });
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
  render(
    <AnswerDesk
      answered={[keyed]}
      picked={keyed}
      snapshot={snapshot}
      onPick={() => {}}
      onAsk={() => {}}
      onOpenKnowledge={() => {}}
    />,
  );
  const table = screen.getByRole('table');
  const cells = () =>
    within(table)
      .getAllByRole('row')
      .slice(1)
      .map((r) => [...r.querySelectorAll('td')].map((td) => td.textContent));
  expect(cells()).toEqual([
    ['202607', '=cmd()', '-5'],
    ['202606', '001', '1,234,567'],
    ['202610', '10', '—'],
  ]);
  const byMonth = screen.getByRole('button', { name: '월로 정렬' });
  await userEvent.click(byMonth);
  await userEvent.click(byMonth);
  expect(cells().map((r) => r[0])).toEqual(['202606', '202607', '202610']);
  expect(byMonth.closest('th')).toHaveAttribute('aria-sort', 'ascending');
  // An empty figure stays last whichever way it is sorted.
  await userEvent.click(screen.getByRole('button', { name: '매출로 정렬' }));
  expect(cells().map((r) => r[2])).toEqual(['1,234,567', '-5', '—']);
  await userEvent.click(screen.getByRole('button', { name: '매출로 정렬' }));
  expect(cells().map((r) => r[2])).toEqual(['-5', '1,234,567', '—']);

  await userEvent.click(screen.getByRole('button', { name: /CSV/ }));
  await waitUntil(() => expect(exported).not.toBe(''));
  expect(exported.split('\n')).toEqual([
    '﻿월,매장,매출',
    "202607,'=cmd(),-5",
    '202606,001,1234567',
    '202610,10,',
  ]);
  vi.restoreAllMocks();
});

test('copying the SQL says it was copied only once it was, and says so when it was not', async () => {
  const writeText = vi.fn().mockRejectedValueOnce(new Error('denied')).mockResolvedValue(undefined);
  Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
  render(
    <AnswerDesk
      answered={[question]}
      picked={question}
      snapshot={snapshot}
      onPick={() => {}}
      onAsk={() => {}}
      onOpenKnowledge={() => {}}
    />,
  );
  await userEvent.click(screen.getByRole('button', { name: 'SQL 복사' }));
  expect(await screen.findByText(/복사하지 못했습니다/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: /복사하지 못했습니다/ }));
  expect(await screen.findByText('복사했습니다')).toBeInTheDocument();
  expect(writeText).toHaveBeenCalledTimes(2);
});

test('the desk is worked by the keys: its answers and its views are tabs, its table a stop', async () => {
  const picked = vi.fn();
  const next = { ...question, id: 'q2', question: '국가별 매출' } as Question;
  render(
    <AnswerDesk
      answered={[question, next]}
      picked={next}
      snapshot={snapshot}
      onPick={picked}
      onAsk={() => {}}
      onOpenKnowledge={() => {}}
    />,
  );
  const shelf = screen.getByRole('tablist', { name: '이 대화의 결과' });
  const views = screen.getByRole('tablist', { name: '국가별 매출' });
  // The answer shown is the shelf's one stop, and names the panel it shows.
  const now = within(shelf).getByRole('tab', { name: '국가별 매출' });
  expect(now).toHaveAttribute('tabindex', '0');
  expect(screen.getByRole('tabpanel', { name: '국가별 매출' })).toContainElement(views);
  now.focus();
  await userEvent.keyboard('{ArrowLeft}');
  expect(picked).toHaveBeenCalledWith('q1');

  const data = within(views).getByRole('tab', { name: '데이터' });
  data.focus();
  await userEvent.keyboard('{End}');
  expect(within(views).getByRole('tab', { name: '근거' })).toHaveFocus();
  expect(screen.getByRole('tabpanel', { name: '근거' })).toHaveTextContent('구매');
  await userEvent.keyboard('{Home}');
  expect(screen.getByRole('region', { name: '결과 표' })).toHaveAttribute('tabindex', '0');
});
