import { cleanup, render, screen, within } from '@testing-library/react';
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
    <AnswerDesk
      answered={[question]}
      picked={question}
      snapshot={snapshot}
      onPick={() => {}}
      onAsk={asked}
      onOpenKnowledge={() => {}}
      open
      onClose={() => {}}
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
  expect(screen.getByText('구매 · 테스트 여부 = Y')).toBeInTheDocument();
});

test('the desk is there only when opened, takes the focus, and gives it back when put away', async () => {
  const opener = document.createElement('button');
  document.body.append(opener);
  opener.focus();
  const closed = vi.fn();
  const props = {
    answered: [question],
    picked: question,
    snapshot,
    onPick: () => {},
    onAsk: () => {},
    onOpenKnowledge: () => {},
    onClose: closed,
  };
  const { rerender } = render(<AnswerDesk {...props} open={false} />);
  expect(screen.queryByRole('complementary')).toBeNull();
  rerender(<AnswerDesk {...props} open />);
  const desk = screen.getByRole('complementary', { name: '결과' });
  expect(within(desk).getByRole('heading', { name: '채널별 매출' })).toHaveFocus();
  await userEvent.keyboard('{Escape}');
  expect(closed).toHaveBeenCalledTimes(1);
  rerender(<AnswerDesk {...props} open={false} />);
  expect(opener).toHaveFocus();
  opener.remove();
});

test("the desk's tabs are one Tab stop, the arrows move between them, and each names its panel", async () => {
  render(
    <AnswerDesk
      answered={[question]}
      picked={question}
      snapshot={snapshot}
      onPick={() => {}}
      onAsk={() => {}}
      onOpenKnowledge={() => {}}
      open
      onClose={() => {}}
    />,
  );
  const tabs = screen.getAllByRole('tab');
  // Its data, then what it was counted from, then what to ask next.
  expect(tabs.map((t) => t.textContent)).toEqual(['데이터', '근거', '이어서']);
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
      open
      onClose={() => {}}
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
      open
      onClose={() => {}}
    />,
  );
  await userEvent.click(screen.getByRole('button', { name: 'SQL 복사' }));
  expect(await screen.findByText(/복사하지 못했습니다/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: /복사하지 못했습니다/ }));
  expect(await screen.findByText('복사했습니다')).toBeInTheDocument();
  expect(writeText).toHaveBeenCalledTimes(2);
});

test('the basis is one strand from what was asked to what came out, only the steps the answer has', async () => {
  render(
    <AnswerDesk
      answered={[question]}
      picked={question}
      snapshot={snapshot}
      onPick={() => {}}
      onAsk={() => {}}
      onOpenKnowledge={() => {}}
      open
      onClose={() => {}}
    />,
  );
  // Its table scrolls, so it is a stop of its own.
  expect(screen.getByRole('region', { name: '결과 표' })).toHaveAttribute('tabindex', '0');
  await userEvent.click(screen.getByRole('tab', { name: '근거' }));
  const strand = screen.getByRole('list', { name: '이 답이 나온 길' });
  const steps = within(strand)
    .getAllByRole('listitem')
    .map((li) => li.querySelector('.desk-strand-title')?.textContent);
  expect(steps).toEqual(['지표', '테이블', '빼고 센 것', '기간', '기준', '결과']);
  expect(within(strand).getByText('3행 × 2열')).toBeInTheDocument();
  expect(screen.getByText('검증된 경로 · QuerySpec')).toBeInTheDocument();
});

test('an answer with no record of what it read says so, and guesses nothing', async () => {
  const unrecorded = {
    ...question,
    answer: { ...question.answer!, read: null },
  } as Question;
  render(
    <AnswerDesk
      answered={[unrecorded]}
      picked={unrecorded}
      snapshot={snapshot}
      onPick={() => {}}
      onAsk={() => {}}
      onOpenKnowledge={() => {}}
      open
      onClose={() => {}}
    />,
  );
  await userEvent.click(screen.getByRole('tab', { name: '근거' }));
  expect(screen.getByText(/근거 기록 없음/)).toBeInTheDocument();
  const strand = screen.getByRole('list', { name: '이 답이 나온 길' });
  const steps = within(strand)
    .getAllByRole('listitem')
    .map((li) => li.querySelector('.desk-strand-title')?.textContent);
  // Only how the question was read: no tables, rules or period worked out again.
  expect(steps).toEqual(['지표', '기준', '결과']);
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
    <AnswerDesk
      answered={[asked]}
      picked={asked}
      snapshot={snapshot}
      onPick={() => {}}
      onAsk={() => {}}
      onOpenKnowledge={() => {}}
      open
      onClose={() => {}}
    />,
  );
};

test('one row of figures is said as figures, each with its name, not as a table to sort', () => {
  deskWith(['매출', '결제 유저 수'], [['93622443', '2343']], ['매출', '결제 유저 수']);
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
  deskWith(
    ['채널', '매출'],
    [
      ['ads', '10'],
      ['organic', '200'],
    ],
  );
  expect(screen.queryByLabelText('값으로 찾기')).toBeNull();
  expect(screen.getByText('2행')).toBeInTheDocument();
  const bars = document.querySelectorAll<HTMLElement>('.result-bar');
  expect([...bars].map((b) => b.style.getPropertyValue('--share'))).toEqual(['0.0500', '1.0000']);
  expect([...bars].every((b) => b.getAttribute('aria-hidden') === 'true')).toBe(true);
  cleanup();

  deskWith(
    ['채널', '매출'],
    Array.from({ length: 12 }, (_, i) => [`c${i}`, String(i)]),
  );
  await userEvent.type(screen.getByLabelText('값으로 찾기'), 'c1');
  expect(screen.getByText('3 / 12행')).toBeInTheDocument();
});

test('one record keeps identifiers and timestamps intact in compact labeled rows', () => {
  const columns = ['기기 ID', '숫자형 식별자', '모델명', '생성 일시', '이름', '등록된 서비스 수'];
  const values = [
    '0002995a-bc40-465c-b0a7-3833f9d72836',
    '0000764',
    'NX-D456B/DS',
    '2025-09-25T13:26:18.643Z',
    null,
    '1',
  ];
  deskWith(columns, [values], ['등록된 서비스 수']);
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
  ).toEqual(values.map((value) => value ?? '—'));
  expect(screen.getByRole('button', { name: /CSV/ })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'SQL 보기' })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'SQL 복사' })).toBeInTheDocument();
});

test('numeric-looking identifiers without measures remain record fields', () => {
  deskWith(['고객 코드', '기기 코드'], [['0000764', '20260925']], []);
  expect(document.querySelector('.desk-record')).toBeInTheDocument();
  expect(document.querySelector('.desk-figures')).not.toBeInTheDocument();
  expect(screen.getAllByRole('definition').map((value) => value.textContent)).toEqual([
    '0000764',
    '20260925',
  ]);
});

test('the result shelf distinguishes sources and regions while keeping the full questions', async () => {
  const labels = ['기기 원장', '단말 기록(EU)', '단말 기록(US)'];
  const sources = {
    ...snapshot,
    tables: labels.map((label, index) => ({
      id: `dw.source_${index}`,
      name: `source_${index}`,
      label,
      columns: [],
    })),
  } as unknown as KnowledgeSnapshot;
  const answered = labels.map((label, index) => ({
    ...question,
    id: `q${index + 1}`,
    question: `시리얼 해시가 B2taPjWC로 시작하는 기기의 ${label}에 있는 기록을 알려주세요.`,
  }));
  const pick = vi.fn();
  render(
    <AnswerDesk
      answered={answered}
      picked={answered[0]}
      snapshot={sources}
      onPick={pick}
      onAsk={() => {}}
      onOpenKnowledge={() => {}}
      open
      onClose={() => {}}
    />,
  );
  const shelf = document.querySelector<HTMLElement>('.desk-shelf');
  expect(shelf).toBeInTheDocument();
  const tabs = within(shelf!).getAllByRole('tab');
  expect(tabs.map((tab) => tab.textContent)).toEqual(labels);
  for (const [index, tab] of tabs.entries()) {
    expect(within(tab).getByTitle(answered[index].question)).toBeInTheDocument();
  }
  await userEvent.click(within(shelf!).getByRole('tab', { name: '단말 기록(US)' }));
  expect(pick).toHaveBeenCalledExactlyOnceWith('q3');
  expect(screen.getByRole('heading', { name: labels[0] })).toHaveAttribute(
    'title',
    answered[0].question,
  );
  await userEvent.click(screen.getByText('질문 보기'));
  expect(screen.getByText(answered[0].question)).toBeVisible();
});
