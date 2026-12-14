import { cleanup, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { Question } from '../../lib/questions';
import { AnswerExplorer } from './AnswerExplorer';
import { waitUntil } from '../../test-wait';

/** The explorer's data is a step away from its board, behind the table view. */
const openTable = () => userEvent.click(screen.getByRole('button', { name: '표로 보기' }));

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
    // What the engine read, as recorded with the answer.
    read: {
      knowledge_version: 4,
      tables: [{ id: 'dw.purchases', label: '구매' }],
      joins: [],
      joins_complete: true,
      rules: [
        {
          how: 'excluded',
          table: 'dw.purchases',
          table_label: '구매',
          column: 'test_yn',
          column_label: '테스트 여부',
          value: 'Y',
        },
      ],
      periods: [
        { table: 'dw.purchases', key: 'day', start: '2026-07-01', end: '2026-07-31', how: '' },
      ],
      filters: [],
    },
  },
} as unknown as Question;

test('an answer on the desk sorts, suggests what to ask next from the knowledge, and says its basis', async () => {
  const asked = vi.fn();
  render(
    <AnswerExplorer
      question={question}
      snapshot={snapshot}
      onAsk={asked}
      onOpenKnowledge={() => {}}
      open
      onClose={() => {}}
    />,
  );
  await openTable();
  const cells = () =>
    within(screen.getByRole('table'))
      .getAllByRole('row')
      .slice(1)
      .map((r) => [...r.querySelectorAll('td')].map((td) => td.textContent).join(''));
  await userEvent.click(screen.getByRole('button', { name: '매출로 정렬' }));
  expect(cells()).toEqual(['organic200', 'store35', 'ads10']);

  // A code the answer did not break down by; the rule column too is a code.
  await userEvent.click(screen.getByText('이어서 물어보기'));
  await userEvent.click(screen.getByRole('button', { name: /국가별로 나눠서 보여줘/ }));
  expect(asked).toHaveBeenCalledWith('국가별로 나눠서 보여줘');
  expect(screen.getByRole('button', { name: /직전 같은 기간과 비교해줘/ })).toBeInTheDocument();

  await userEvent.click(screen.getByRole('tab', { name: '근거 흐름' }));
  expect(screen.getByText('구매')).toBeInTheDocument();
  expect(screen.getByText('구매 · 테스트 여부 = Y')).toBeInTheDocument();
});

test("the explorer's tabs are one Tab stop, the arrows move between them, and each names its panel", async () => {
  render(
    <AnswerExplorer
      question={question}
      snapshot={snapshot}
      onAsk={() => {}}
      onOpenKnowledge={() => {}}
      open
      onClose={() => {}}
    />,
  );
  const tabs = screen.getAllByRole('tab');
  // The answer at a glance, then how it was made, then the flow of its evidence.
  expect(tabs.map((t) => t.textContent)).toEqual(['한눈에 보기', '이 답을 만든 과정', '근거 흐름']);
  expect(tabs.map((t) => t.tabIndex)).toEqual([0, -1, -1]);
  tabs[0].focus();
  await userEvent.keyboard('{ArrowRight}');
  expect(tabs[1]).toHaveFocus();
  expect(tabs[1]).toHaveAttribute('aria-selected', 'true');
  expect(screen.getByRole('tabpanel')).toHaveAttribute('aria-labelledby', tabs[1].id);
  await userEvent.keyboard('{End}');
  expect(tabs[2]).toHaveAttribute('aria-selected', 'true');
  await userEvent.keyboard('{ArrowRight}');
  expect(tabs[0]).toHaveAttribute('aria-selected', 'true');
});

test('CSV exports the projected table and retains surrogate keys without compact number formatting', async () => {
  const { downloadAnswerCsv } = await import('./AnswerData');
  const base = question.answer!;
  const projected = {
    ...base,
    columns: ['Area', 'Ticket', 'Volume'],
    rows: [['A', '+00123456', '12000']],
    spec: {
      ...base.spec!,
      dimensions: [
        { table: 'db.logs', column: 'area', label: 'Area' },
        { table: 'db.logs', column: 'ticket', label: 'Ticket' },
      ],
      measures: [
        { table: 'db.logs', column: 'volume', label: 'Volume', aggregation: 'sum' },
        { table: 'db.logs', column: 'ticket', label: 'Ordering reference', aggregation: 'min' },
      ],
    },
    column_schema: {
      version: 1,
      columns: [{ role: 'dimension' }, { role: 'dimension' }, { role: 'measure' }],
    },
  } as unknown as NonNullable<Question['answer']>;
  let bytes: Promise<ArrayBuffer> | undefined;
  vi.spyOn(URL, 'createObjectURL').mockImplementation((blob) => {
    bytes = (blob as Blob).arrayBuffer();
    return 'blob:csv';
  });
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
  downloadAnswerCsv(projected);
  expect(new TextDecoder().decode(await bytes)).toBe("Area,Ticket,Volume\nA,'+00123456,12000");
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
    <AnswerExplorer
      question={keyed}
      snapshot={snapshot}
      onAsk={() => {}}
      onOpenKnowledge={() => {}}
      open
      onClose={() => {}}
    />,
  );
  await openTable();
  const table = screen.getByRole('table');
  const cells = () =>
    within(table)
      .getAllByRole('row')
      .slice(1)
      .map((r) => [...r.querySelectorAll('td')].map((td) => td.textContent));
  expect(cells()).toEqual([
    ['202607', '=cmd()', '-5'],
    ['202606', '001', '1,234,567'],
    ['202610', '10', '-'],
  ]);
  const byMonth = screen.getByRole('button', { name: '월로 정렬' });
  await userEvent.click(byMonth);
  await userEvent.click(byMonth);
  expect(cells().map((r) => r[0])).toEqual(['202606', '202607', '202610']);
  expect(byMonth.closest('th')).toHaveAttribute('aria-sort', 'ascending');
  // An empty figure stays last whichever way it is sorted.
  await userEvent.click(screen.getByRole('button', { name: '매출로 정렬' }));
  expect(cells().map((r) => r[2])).toEqual(['1,234,567', '-5', '-']);
  await userEvent.click(screen.getByRole('button', { name: '매출로 정렬' }));
  expect(cells().map((r) => r[2])).toEqual(['-5', '1,234,567', '-']);

  await userEvent.click(screen.getByRole('button', { name: 'CSV 받기 (Excel)' }));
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
    <AnswerExplorer
      question={question}
      snapshot={snapshot}
      onAsk={() => {}}
      onOpenKnowledge={() => {}}
      open
      onClose={() => {}}
    />,
  );
  expect(screen.queryByRole('button', { name: 'SQL 복사' })).toBeNull();
  await userEvent.click(screen.getByRole('button', { name: 'SQL 보기' }));
  await userEvent.click(
    within(screen.getByRole('dialog', { name: 'SQL' })).getByRole('button', {
      name: 'SQL 복사',
    }),
  );
  expect(await screen.findByText(/복사하지 못했습니다/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: /복사하지 못했습니다/ }));
  expect(await screen.findByText('복사했습니다')).toBeInTheDocument();
  expect(writeText).toHaveBeenCalledTimes(2);
});

test('the basis is one strand from what was asked to what came out, only the steps the answer has', async () => {
  render(
    <AnswerExplorer
      question={question}
      snapshot={snapshot}
      onAsk={() => {}}
      onOpenKnowledge={() => {}}
      open
      onClose={() => {}}
    />,
  );
  // Its table scrolls, so it is a stop of its own.
  await openTable();
  expect(screen.getByRole('region', { name: '결과 표' })).toHaveAttribute('tabindex', '0');
  await userEvent.click(screen.getByRole('tab', { name: '근거 흐름' }));
  const flow = screen.getByRole('tabpanel');
  expect(within(flow).getByText('구매')).toBeInTheDocument();
  expect(within(flow).getByText('구매 · 테스트 여부 = Y')).toBeInTheDocument();
  expect(within(flow).getByText('3행')).toBeInTheDocument();
  expect(within(flow).getByText('검증된 경로 · QuerySpec')).toBeInTheDocument();
});

test('an answer with no record of what it read says so, and guesses nothing', async () => {
  const unrecorded = {
    ...question,
    answer: { ...question.answer!, read: null },
  } as Question;
  render(
    <AnswerExplorer
      question={unrecorded}
      snapshot={snapshot}
      onAsk={() => {}}
      onOpenKnowledge={() => {}}
      open
      onClose={() => {}}
    />,
  );
  await userEvent.click(screen.getByRole('tab', { name: '근거 흐름' }));
  expect(screen.getByText(/근거 기록 없음/)).toBeInTheDocument();
  expect(screen.queryByText('구매', { exact: true })).toBeNull();
  expect(screen.queryByText('구매 · 테스트 여부 = Y')).toBeNull();
});

const deskWith = (columns: string[], rows: (string | null)[][], measures?: string[]) => {
  const answer = question.answer!;
  const spec = measures
    ? {
        ...answer.spec!,
        dimensions: [],
        measures: measures.map((label) => ({ metric: null, label, divide_by: null })),
      }
    : answer.spec;
  const asked = { ...question, answer: { ...answer, columns, rows, spec } } as Question;
  render(
    <AnswerExplorer
      question={asked}
      snapshot={snapshot}
      onAsk={() => {}}
      onOpenKnowledge={() => {}}
      open
      onClose={() => {}}
    />,
  );
};
const tableWith = async (...args: Parameters<typeof deskWith>) => {
  deskWith(...args);
  await openTable();
};

test('one row of figures is said as figures, each with its name, not as a table to sort', async () => {
  await tableWith(['매출', '결제 유저 수'], [['93622443', '2343']], ['매출', '결제 유저 수']);
  expect(document.querySelector('.desk-figures')).toBeInTheDocument();
  expect(document.querySelector('.desk-record')).not.toBeInTheDocument();
  expect(screen.queryByRole('table')).toBeNull();
  expect(screen.queryByRole('searchbox')).toBeNull();
  expect(screen.queryByLabelText('값으로 찾기')).toBeNull();
  const terms = screen.getAllByRole('term').map((d) => d.textContent);
  const values = screen.getAllByRole('definition').map((d) => d.textContent);
  expect(terms).toEqual(['매출', '결제 유저 수']);
  expect(values[0]).toContain('93,622,443');
  expect(values[1]).toContain('2,343');
});

test('a few rows are not offered a search; many are, and its figures are drawn as shares', async () => {
  await tableWith(
    ['채널', '매출'],
    [
      ['ads', '10'],
      ['organic', '200'],
    ],
  );
  expect(screen.queryByLabelText('값으로 찾기')).toBeNull();
  expect(screen.getByRole('region', { name: '결과' })).toHaveTextContent('2행');
  const bars = document.querySelectorAll<HTMLElement>('.result-bar');
  expect([...bars].map((b) => b.style.getPropertyValue('--share'))).toEqual(['0.0500', '1.0000']);
  expect([...bars].every((b) => b.getAttribute('aria-hidden') === 'true')).toBe(true);
  cleanup();

  await tableWith(
    ['채널', '매출'],
    Array.from({ length: 12 }, (_, i) => [`c${i}`, String(i)]),
  );
  await userEvent.type(screen.getByLabelText('값으로 찾기'), 'c1');
  expect(screen.getByText('3 / 12행')).toBeInTheDocument();
});

test('one record keeps identifiers and timestamps intact in compact labeled rows', async () => {
  const columns = ['기기 ID', '숫자형 식별자', '모델명', '생성 일시', '이름', '등록된 서비스 수'];
  const values = [
    '0002995a-bc40-465c-b0a7-3833f9d72836',
    '0000764',
    'SM-F946B/DS',
    '2025-09-25T13:26:18.643Z',
    null,
    '1',
  ];
  await tableWith(columns, [values], ['등록된 서비스 수']);
  const record = document.querySelector<HTMLElement>('.desk-record');
  expect(record).toBeInTheDocument();
  expect(document.querySelector('.desk-figures')).not.toBeInTheDocument();
  expect(screen.queryByRole('table')).not.toBeInTheDocument();
  expect(screen.queryByLabelText('값으로 찾기')).not.toBeInTheDocument();
  expect(
    within(record!)
      .getAllByRole('term')
      .map((term) => term.textContent),
  ).toEqual(columns);
  expect(
    within(record!)
      .getAllByRole('definition')
      .map((value) => value.textContent),
  ).toEqual(values.map((value) => value ?? '-'));
  expect(screen.getByRole('button', { name: 'CSV 받기 (Excel)' })).toBeInTheDocument();
  expect(screen.queryByRole('tab', { name: 'SQL' })).toBeNull();
  expect(screen.getByRole('button', { name: 'SQL 보기' })).toBeInTheDocument();
});

test('numeric-looking identifiers without measures remain record fields', async () => {
  await tableWith(['고객 코드', '기기 코드'], [['0000764', '20260925']], []);
  expect(document.querySelector('.desk-record')).toBeInTheDocument();
  expect(document.querySelector('.desk-figures')).not.toBeInTheDocument();
  expect(screen.getAllByRole('definition').map((value) => value.textContent)).toEqual([
    '0000764',
    '20260925',
  ]);
});

test('the explorer stays on the answer opened from the conversation, without an answer selector', () => {
  render(<AnswerExplorer question={question} snapshot={snapshot} open onClose={() => {}} />);
  expect(screen.getByRole('heading', { level: 2, name: question.question })).toBeVisible();
  expect(screen.queryByRole('combobox')).toBeNull();
});

test('closing SQL keeps the explorer on its tab', async () => {
  const close = vi.fn();
  render(<AnswerExplorer question={question} snapshot={snapshot} open onClose={close} />);
  await userEvent.click(screen.getByRole('tab', { name: '근거 흐름' }));
  await userEvent.click(screen.getByRole('button', { name: 'SQL 보기' }));
  const sql = screen.getByRole('dialog', { name: 'SQL' });
  await userEvent.click(within(sql).getByRole('button', { name: '닫기' }));
  expect(screen.queryByRole('dialog', { name: 'SQL' })).toBeNull();
  expect(screen.getByRole('tab', { name: '근거 흐름' })).toHaveAttribute('aria-selected', 'true');
  expect(close).not.toHaveBeenCalled();
});

test('verification remains available inside the explorer only for an editor', async () => {
  const direct = { ...question, answer: { ...question.answer!, engine: 'direct' as const } };
  const verify = vi.fn();
  const { rerender } = render(<AnswerExplorer question={direct} open onClose={() => {}} />);
  expect(
    screen.queryByRole('button', { name: '이 답이 맞아요 · 확인한 답으로 남기기' }),
  ).toBeNull();
  rerender(<AnswerExplorer question={direct} open onClose={() => {}} onVerify={verify} />);
  await userEvent.click(
    screen.getByRole('button', { name: '이 답이 맞아요 · 확인한 답으로 남기기' }),
  );
  expect(verify).toHaveBeenCalledOnce();
  rerender(<AnswerExplorer question={direct} open onClose={() => {}} />);
  expect(
    screen.queryByRole('button', { name: '이 답이 맞아요 · 확인한 답으로 남기기' }),
  ).toBeNull();
});

test('the explorer opens on the tab asked for, and every opening starts there again', async () => {
  const props = { question, snapshot, open: true, onClose: () => {} };
  const { rerender } = render(<AnswerExplorer {...props} initialTab="process" opening={1} />);
  expect(screen.getByRole('tab', { name: '이 답을 만든 과정' })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  expect(screen.getByRole('heading', { level: 2, name: question.question })).toHaveFocus();
  await userEvent.click(screen.getByRole('tab', { name: '근거 흐름' }));
  // Opened again on the same answer and tab, it is not left where it was moved to.
  rerender(<AnswerExplorer {...props} initialTab="process" opening={2} />);
  expect(screen.getByRole('tab', { name: '이 답을 만든 과정' })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  rerender(<AnswerExplorer {...props} initialTab="explore" opening={3} />);
  expect(screen.getByRole('tab', { name: '한눈에 보기' })).toHaveAttribute('aria-selected', 'true');
});
