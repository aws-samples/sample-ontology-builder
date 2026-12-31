import userEvent from '@testing-library/user-event';
import { fireEvent, render, screen } from '@testing-library/react';
import { useContext } from 'react';
import { describe, expect, it, test } from 'vitest';
import { answerColumns, cellText, csvCell } from '../../lib/answer-columns';
import type { Answer, Measure, Question } from '../../lib/questions';
import { pairedTrends } from '../../lib/answer-trend';
import { CalculationResult, ReportResult } from './CalculationResult';
import { ResultTable } from './ResultTable';
import { StoredReport } from './StoredReport';

function result(values: (string | null)[], measure: Partial<Measure> = {}): Answer {
  const label = measure.label ?? 'Revenue';
  return {
    question: 'Revenue by area',
    status: 'answered',
    engine: 'queryspec',
    spec: {
      dimensions: [{ table: 'sales', column: 'area', label: 'Area', time_grain: null }],
      measures: [{ metric: 'revenue', divide_by: null, label, ...measure }],
      period: null,
      reason: '',
    },
    sql: '',
    columns: ['Area', label],
    column_types: ['bigint', 'decimal(38,8)'],
    column_schema: { version: 1, columns: [{ role: 'dimension' }, { role: 'measure' }] },
    rows: values.map((v, i) => [String(30000 + i), v]),
    notes: [],
    message: '',
    clarification: null,
    knowledge_version: 1,
    elapsed_ms: {},
    scanned_bytes: 0,
  };
}

function rows(answer: Answer) {
  const question: Question = {
    id: 'revenue',
    conversation_id: 'report',
    question: answer.question,
    asked_at: '2026-01-01T00:00:00Z',
    finished_at: '2026-01-01T00:00:02Z',
    status: 'answered',
    answer,
    error: '',
    term_answer: null,
    knowledge_added: null,
  };
  const { container } = render(<StoredReport results={[question]} />);
  return Array.from(container.querySelectorAll('tbody tr'), (row) =>
    Array.from(row.querySelectorAll('td'), (cell) => cell.textContent),
  );
}

describe('stored report table precision', () => {
  it('uses only the decimal places present in each measure, preserving numeric keys and exact amounts', () => {
    const answer = result(['9007199254740993.01', '-200000.3', '0', null]);
    answer.columns.push('Length');
    answer.column_schema!.columns.push({ role: 'measure' });
    answer.column_types!.push('decimal(20,8)');
    answer.spec!.measures.unshift({ metric: 'length', label: 'Length', divide_by: null });
    answer.rows.forEach((row, i) => row.push(['0.000007', '3.50', '0', '-0.2'][i]));
    expect(rows(answer)).toEqual([
      ['30000', '9,007,199,254,740,993.01', '0.000007'],
      ['30001', '-200,000.30', '3.500000'],
      ['30002', '0.00', '0.000000'],
      ['30003', '-', '-0.200000'],
    ]);
  });

  it('keeps the scale of trailing zeroes in the returned strings without changing the desk, source or CSV', () => {
    const answer = result(['1.20', '2.3']);
    const original = structuredClone(answer);
    expect(rows(answer).map((r) => r[1])).toEqual(['1.20', '2.30']);
    expect(answer).toEqual(original);
    const formats = answerColumns(answer);
    expect(answer.rows.map((row) => csvCell(row[1], formats[1]))).toEqual(['1.20', '2.3']);
    const { container } = render(
      <ResultTable answer={answer} className="desk" formats={formats} full grown />,
    );
    expect(
      Array.from(container.querySelectorAll('tbody td:last-child'), (c) => c.textContent),
    ).toEqual(['1.2', '2.3']);
  });

  it('respects explicitly requested precision, including zero', () => {
    expect(rows(result(['2.1', '1.513'], { decimals: 0 })).map((r) => r[1])).toEqual(['2', '2']);
    expect(rows(result(['2', '1.5'], { decimals: 3 })).map((r) => r[1])).toEqual([
      '2.000',
      '1.500',
    ]);
  });

  it('leaves every cell in the column alone when its scale, unit or role is not established', () => {
    const legacy = result(['2.1', '3.02']);
    legacy.column_schema = null;
    const unknown = result(['2.1', '3.02']);
    unknown.column_schema!.columns[1].role = 'unknown';
    const label = result(['2.1', '3.02']);
    label.spec!.measures[0].label = 'Other';
    const text = result(['2.1', '3.02']);
    text.column_types![1] = 'varchar';
    const currency = result(['2.1', '3.021']);
    currency.column_readings = ['', 'usd'];
    const percent = result(['0.012', '0.03599']);
    percent.column_readings = ['', 'percent'];
    for (const answer of [
      legacy,
      unknown,
      label,
      text,
      currency,
      percent,
      result(['0.12', '1.2'], { label: 'Share (%)' }),
      result(['1.1', '2.301'], { divide_by: 'days' }),
      result(['1', '2.1234567']),
      result(['2.1', '3.02', '1.2e8']),
      result(['2.1', '3.02', '001']),
    ]) {
      const format = answerColumns(answer)[1];
      expect(rows(answer).map((r) => r[1])).toEqual(
        answer.rows.map((r) => cellText(r[1], format, true)),
      );
    }
  });
});

function series(label: string, points: string[]): Question {
  const answer = result(points, { label });
  answer.spec!.dimensions = [
    { table: 'sales', column: 'ordered', label: 'Month', time_grain: 'month' },
  ];
  answer.columns[0] = 'Month';
  answer.column_types![0] = 'date';
  answer.rows.forEach((row, i) => {
    row[0] = new Date(Date.UTC(2024, i, 1)).toISOString().slice(0, 10);
  });
  return {
    id: label,
    conversation_id: 'report',
    question: label,
    asked_at: '2026-01-01T00:00:00Z',
    finished_at: '2026-01-01T00:00:02Z',
    status: 'answered',
    answer,
    error: '',
    term_answer: null,
    knowledge_added: null,
  };
}

function seriesPair() {
  return [
    series('Units', ['70', '82', '48', '90', '23']),
    series('Revenue', ['23000.3', '40321.85', '22000.8', '31000.2', '0']),
  ];
}

test('compare like periods on separate scales, then inspect both complete tables', async () => {
  const user = userEvent.setup();
  const results = seriesPair();
  const { container } = render(<StoredReport results={results} />);
  const plots = container.querySelectorAll<HTMLElement>('.trend-plot');
  expect(plots).toHaveLength(2);
  expect(screen.queryByRole('table')).toBeNull();
  expect(plots[0].parentElement!.querySelector('figcaption')).toHaveTextContent('90');
  expect(plots[1].parentElement!.querySelector('figcaption')).toHaveTextContent('40,321.85');
  plots[0].focus();
  await user.keyboard('{Home}{ArrowRight}');
  expect(container.querySelectorAll('.trend-crosshair')).toHaveLength(2);
  const readout = container.querySelector('[aria-live="polite"]');
  expect(readout).toHaveTextContent('Units 82');
  expect(readout).toHaveTextContent('Revenue 40,321.85');
  await user.keyboard('{End}');
  expect(readout).toHaveTextContent('Revenue 0.00');
  await user.keyboard('{Escape}');
  expect(container.querySelector('.trend-crosshair')).toBeNull();
  const table = screen.getByRole('button', { name: '표' });
  await user.click(table);
  expect(table).toHaveAttribute('aria-pressed', 'true');
  expect(container.querySelector('.trend-plot')).toBeNull();
  const tables = screen.getAllByRole('table');
  expect(tables).toHaveLength(2);
  for (const t of tables) expect(t.querySelectorAll('tbody tr')).toHaveLength(5);
  expect(tables[1]).toHaveTextContent('31,000.20');
  await user.click(screen.getByRole('button', { name: '추세' }));
  expect(container.querySelectorAll('.trend-plot')).toHaveLength(2);
  expect(container.querySelector('.trend-crosshair')).toBeNull();
});

test('the shared date survives focus moving between plots but not leaving the report', async () => {
  const user = userEvent.setup();
  const { container } = render(
    <>
      <StoredReport results={seriesPair()} />
      <StoredReport results={seriesPair()} />
    </>,
  );
  const plots = container.querySelectorAll<HTMLElement>('.trend-plot');
  plots[0].focus();
  await user.keyboard('{Home}{ArrowRight}');
  // On touch the new date is selected before the previous plot loses focus.
  await user.tab();
  expect(plots[1]).toHaveFocus();
  expect(container.querySelectorAll('.trend-crosshair')).toHaveLength(2);
  await user.keyboard('{ArrowRight}');
  expect(plots[0].parentElement!.querySelector('figcaption')).toHaveTextContent('48');
  expect(plots[1].parentElement!.querySelector('figcaption')).toHaveTextContent('22,000.80');
  await user.tab();
  expect(container.querySelector('.trend-crosshair')).toBeNull();
});

test('each aligned table follows the other in time only, within its report', async () => {
  const user = userEvent.setup();
  render(<StoredReport results={seriesPair()} />);
  await user.click(screen.getByRole('button', { name: '표' }));
  const left = screen.getByRole('table', { name: 'Units' }).parentElement!;
  const right = screen.getByRole('table', { name: 'Revenue' }).parentElement!;
  for (const frame of [left, right]) {
    Object.defineProperty(frame, 'scrollHeight', { value: 500, configurable: true });
    Object.defineProperty(frame, 'clientHeight', { value: 200 });
  }
  left.scrollLeft = 45;
  left.scrollTop = 150;
  fireEvent.scroll(left);
  expect(right.scrollTop).toBe(150);
  expect(right.scrollLeft).toBe(0);
  // The first frame is already moving when the reflected scroll event arrives.
  left.scrollTop = 175;
  fireEvent.scroll(right);
  expect(left.scrollTop).toBe(175);
  right.scrollTop = 75;
  fireEvent.scroll(right);
  expect(left.scrollTop).toBe(75);
  expect(left.scrollLeft).toBe(45);
  Object.defineProperty(right, 'scrollHeight', { value: 520 });
  right.scrollTop = 110;
  fireEvent.scroll(right);
  expect(left.scrollTop).toBe(75);
});

test('preserve both tables for different periods, ambiguous axes, missing or unsafe values', () => {
  const changes: ((a: Answer) => void)[] = [
    (a) => {
      a.rows[0][0] = '2023-12-01';
    },
    (a) => {
      a.rows[2][0] = a.rows[1][0];
    },
    (a) => {
      a.rows.reverse();
    },
    (a) => {
      a.spec!.dimensions[0].column = 'delivered';
    },
    (a) => {
      a.spec!.dimensions[0].time_grain = 'day';
    },
    (a) => {
      a.rows[1][1] = null;
    },
    (a) => {
      a.rows[1][1] = '9007199254740993';
    },
    (a) => {
      a.rows.pop();
    },
    (a) => {
      a.spec!.measures.push({ label: 'Returns', metric: 'returns', divide_by: null });
    },
    (a) => {
      a.columns.push('Region');
      a.rows.forEach((row) => row.push('east'));
    },
  ];
  for (const change of changes) {
    const results = seriesPair();
    change(results[1].answer!);
    const { container, unmount } = render(<StoredReport results={results} />);
    expect(container.querySelector('.report-switch')).toBeNull();
    expect(container.querySelectorAll('table')).toHaveLength(2);
    unmount();
  }
});

test('matching gaps, malformed calendar keys and conflicting column descriptions do not qualify', () => {
  const [a, b] = seriesPair().map((q) => q.answer!);
  expect(pairedTrends([a, b])).toBe(true);
  for (const time of ['2024-13-01', '2024-02-30', '2024-02-02', '2024-02-01T12:00:00Z']) {
    a.rows[1][0] = b.rows[1][0] = time;
    expect(pairedTrends([a, b])).toBe(false);
  }
  a.rows[1][0] = b.rows[1][0] = '2024-02-01';
  a.rows[4][0] = b.rows[4][0] = '2025-01-01';
  expect(pairedTrends([a, b])).toBe(false);
  a.rows[4][0] = b.rows[4][0] = '2024-05-01';
  for (const row of [...a.rows, ...b.rows]) row[0] = row[0]!.slice(0, 7);
  expect(pairedTrends([a, b])).toBe(true);
  for (const change of [
    (q: Answer) => {
      q.column_schema!.columns[0].role = 'dimension_label';
    },
    (q: Answer) => {
      q.column_schema!.columns[1].role = 'unknown';
    },
    (q: Answer) => {
      q.column_types!.pop();
    },
    (q: Answer) => {
      q.rows[0][1] = '007';
    },
    (q: Answer) => {
      q.spec!.measures[0].label = q.columns[1] = ' UNITS ';
    },
  ]) {
    const candidate = structuredClone(b);
    change(candidate);
    expect(pairedTrends([a, candidate])).toBe(false);
  }
});

test.each(['Compare by month', 'Units and Revenue'])(
  'name each measure under a repeated title %s',
  (question) => {
    const pair = seriesPair().map((q) => ({ ...q, question }));
    render(<StoredReport results={pair} />);
    expect(screen.getByRole('heading', { name: question + ' · Units' })).toBeVisible();
    expect(screen.getByRole('heading', { name: question + ' · Revenue' })).toBeVisible();
  },
);

describe('the results of one answer', () => {
  const part = (id: string, columns: string[], rows: string[][], change: Partial<Answer> = {}) =>
    ({
      id,
      conversation_id: 'report',
      question: `A long question for ${id}`,
      asked_at: '2026-01-01T00:00:00Z',
      finished_at: null,
      status: 'answered',
      error: '',
      term_answer: null,
      knowledge_added: null,
      answer: {
        ...result([]),
        engine: 'direct',
        spec: null,
        column_schema: null,
        column_types: columns.map((_, i) => (i ? 'bigint' : 'varchar')),
        columns,
        rows,
        ...change,
      },
    }) as Question;
  const shops = part(
    'shops',
    ['City', 'Shops'],
    [
      ['Oslo', '3'],
      ['Bergen', '4'],
    ],
  );
  const staff = part(
    'staff',
    ['City', 'Staff'],
    [
      ['Oslo', '31'],
      ['Bergen', '42'],
    ],
  );
  const wide = part(
    'wide',
    ['City', 'Shops', 'Staff', 'Orders'],
    [
      ['Oslo', '3', '31', '900'],
      ['Bergen', '4', '42', '800'],
    ],
  );
  const titles = new Map([
    ['shops', { text: 'Shops by city', asked: shops.question }],
    ['staff', { text: staff.question }],
    ['wide', { text: 'All by city', asked: wide.question }],
  ]);
  const order = ['wide', 'shops', 'staff'];
  const sections = (container: HTMLElement) =>
    [...container.querySelectorAll<HTMLElement>('[data-result-id]')].map(
      ({ dataset: { resultId, start, wide: across } }) =>
        [resultId, start !== undefined && 'start', across !== undefined && 'wide'].filter(Boolean),
    );

  test('each stands under its number among all of them, and its title gives the question', async () => {
    const user = userEvent.setup();
    render(<StoredReport results={[shops, staff]} order={order} titles={titles} status="…" busy />);
    expect(screen.getAllByRole('heading', { level: 3 }).map((h) => h.textContent)).toEqual([
      '02Shops by city',
      `03${staff.question}`,
    ]);
    // A title that is the question itself has nothing to open.
    const asked = screen.getByRole('button', { name: '‘Shops by city’의 질문 원문' });
    expect(screen.getAllByRole('button', { name: /질문 원문/ })).toEqual([asked]);
    const question = document.getElementById(asked.getAttribute('aria-controls')!)!;
    expect(question).not.toBeVisible();
    await user.click(asked);
    expect(question).toBeVisible();
    expect(question).toHaveTextContent(shops.question);
    expect(screen.getByRole('status')).toHaveAttribute('data-busy');
  });

  test('one already read keeps its table and its side when others come in before it', () => {
    const { container, rerender } = render(
      <StoredReport results={[shops]} several={false} order={order} titles={titles} />,
    );
    const table = container.querySelector('table');
    expect(screen.queryByRole('heading')).toBeNull();
    rerender(<StoredReport results={[shops, staff]} order={order} titles={titles} />);
    expect(container.querySelector('table')).toBe(table);
    expect(sections(container)).toEqual([['shops'], ['staff']]);
    // Beside the newcomer it would have moved across the page: it begins a row instead.
    const first = part(
      'first',
      ['City', 'Vans'],
      [
        ['Oslo', '1'],
        ['Bergen', '2'],
      ],
    );
    rerender(
      <StoredReport results={[first, shops, staff]} order={['first', ...order]} titles={titles} />,
    );
    expect(sections(container)).toEqual([['first'], ['shops', 'start'], ['staff']]);
    expect(container.querySelector('[data-result-id="shops"] table')).toBe(table);
    rerender(
      <StoredReport
        results={[first, wide, shops, staff]}
        order={['first', ...order]}
        titles={titles}
      />,
    );
    expect(sections(container)[1]).toEqual(['wide', 'wide']);
    expect(container.querySelector('[data-result-id="shops"] table')).toBe(table);
  });

  test('one that has only its place yet tells nothing of what its record has already', () => {
    const noted = { code: 'answer.truncated', params: {}, text: '처음 1,000행입니다.' };
    const early = part('shops', shops.answer!.columns, shops.answer!.rows as string[][], {
      notes: [noted],
    });
    const props = { order, titles, onChecks: () => {} };
    const { container, rerender } = render(
      <StoredReport
        results={[early, staff]}
        waiting={new Map([['shops', 'checking']])}
        {...props}
      />,
    );
    const place = container.querySelector('[data-place="shops"]')!;
    expect(place).toHaveTextContent(/^02Shops by city확인 중/);
    expect(place.querySelector('table')).toBeNull();
    expect(screen.queryByRole('button', { name: /확인할 점/ })).toBeNull();
    expect(screen.queryByText('Bergen', { exact: true })).toBe(
      container.querySelector('[data-result-id="staff"] tbody tr:last-child td'),
    );
    // The one that is in says so for as long as another is not.
    expect(container.querySelector('[data-result-id="staff"] header')).toHaveTextContent('완료');
    rerender(<StoredReport results={[early, staff]} waiting={new Map()} {...props} />);
    expect(container.querySelector('[data-result-id="shops"]')).toBe(place);
    expect(place.querySelector('table')).not.toBeNull();
    expect(screen.getByRole('button', { name: /확인할 점/ })).toBeVisible();
    expect(container.querySelector('.report-result-state')).toBeNull();
  });

  test('a place takes the whole width, and one read beside it stays on its side', () => {
    const { container, rerender } = render(
      <StoredReport
        results={[shops, staff]}
        waiting={new Map([['shops', 'calculating']])}
        order={['shops', 'staff']}
        titles={titles}
      />,
    );
    expect(container.querySelector('[data-place]')).toHaveAttribute('data-wide');
    const table = container.querySelector('[data-result-id="staff"] table');
    rerender(<StoredReport results={[shops, staff]} order={['shops', 'staff']} titles={titles} />);
    expect(sections(container)).toEqual([['shops'], ['staff', 'start']]);
    expect(container.querySelector('[data-result-id="staff"] table')).toBe(table);
  });

  test('what changes how a number is read is said at its own result, and leads to its checks', async () => {
    const user = userEvent.setup();
    const cut = { code: 'answer.truncated', params: {}, text: 'only the first rows' };
    const seen: string[] = [];
    render(
      <StoredReport
        results={[
          { ...shops, answer: { ...shops.answer!, notes: [cut] } },
          { ...staff, answer: { ...staff.answer!, notes: [{ ...cut, code: 'period.whole' }] } },
        ]}
        titles={titles}
        onChecks={({ id }) => seen.push(id)}
      />,
    );
    // What only says how it was read waits on the line under them all.
    const [checks, ...others] = screen.getAllByRole('button', { name: /확인할 점/ });
    expect(others).toEqual([]);
    expect(checks.closest('[data-result-id]')).toHaveAttribute('data-result-id', 'shops');
    await user.click(checks);
    expect(seen).toEqual(['shops']);
  });

  test('a card being written in goes on as it is when it becomes the first of a report', async () => {
    const user = userEvent.setup();
    const draw = (question: Question) => (
      <>
        <CalculationResult answer={question.answer!} snapshot={undefined} />
        <Card question={question} />
      </>
    );
    // What a card has of its own is not drawn for a result that a report heads.
    function Card({ question }: { question: Question }) {
      return useContext(ReportResult) ? null : <input aria-label={question.id} />;
    }
    const { rerender } = render(<StoredReport results={[shops]} several={false} draw={draw} />);
    const box = screen.getByRole('textbox', { name: 'shops' });
    await user.type(box, 'was missing');
    rerender(<StoredReport results={[shops, staff]} titles={titles} draw={draw} />);
    expect(screen.getByRole('textbox', { name: 'shops' })).toBe(box);
    expect(box).toHaveValue('was missing');
    expect(box).toHaveFocus();
    expect(screen.queryByRole('textbox', { name: 'staff' })).toBeNull();
  });

  test('what asks back or may not be shown stands in its place without a number', () => {
    const held = { ...staff, withheld: 'access.tables', answer: null } as Question;
    const { container } = render(
      <StoredReport
        results={[shops, held]}
        titles={titles}
        instead={(question) => question.withheld && <p>not yours</p>}
      />,
    );
    expect(container).toHaveTextContent('not yours');
    expect(container).not.toHaveTextContent(staff.question);
    expect(screen.getAllByRole('heading', { level: 3 })).toHaveLength(1);
  });
});
