import { render, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeAll, expect, test } from 'vitest';
import { markdownReader, ModelMarkdown } from '../../components/ModelMarkdown';
import type { Answer, Question } from '../../lib/questions';
import { AnswerReport, ExplainedResults } from './AnswerReport';
import { DrawnTables } from './RepeatedTables';
import { reportTables } from './StoredReport';

// It comes on its own (ModelMarkdown): here before any test waits for what it draws.
beforeAll(async () => void (await markdownReader()));

function result(
  id: string,
  columns: string[],
  rows: Answer['rows'],
  extra: Partial<Answer> = {},
): Question {
  return {
    id,
    conversation_id: 'thread',
    question: id,
    status: 'answered',
    asked_at: '2026-04-01T00:00:00Z',
    finished_at: '2026-04-01T00:00:01Z',
    error: '',
    term_answer: null,
    knowledge_added: null,
    answer: {
      question: id,
      status: 'answered',
      columns,
      rows,
      message: '',
      sql: '',
      spec: null,
      notes: [],
      clarification: null,
      knowledge_version: 2,
      scanned_bytes: 0,
      elapsed_ms: {},
      ...extra,
    },
  };
}

const measures = ['포장 수', '상차 수'];
const totals = result('totals', measures, [['38', '24']], {
  spec: {
    dimensions: [],
    period: null,
    reason: '',
    measures: measures.map((label) => ({ label, metric: label, divide_by: null })),
  },
  evidence: measures.map((about, segment) => ({
    about,
    document_id: 'cargo',
    document: '배송 규정',
    kind: 'metric',
    segment,
    text: about,
    quote: about,
  })),
});
const byArea = result(
  'areas',
  ['창고', '배송 건수'],
  [
    ['서부', '17'],
    ['동부', '21'],
  ],
  {
    spec: {
      dimensions: [{ label: '창고', table: 'dispatch', column: 'area', time_grain: null }],
      measures: [{ label: '배송 건수', metric: '배송 건수', divide_by: null }],
      period: null,
      reason: '',
    },
  },
);
const ranked = result(
  'ranks',
  ['차량', '낮', '낮 순위', '밤', '밤 순위'],
  [
    ['Van-A', '9.405', '1', '3.120', '12'],
    ['Van-B', '7.330', '8', '6.024', '3'],
  ],
);

const text = `운송 실적을 비교했습니다.

**계산 기준**

- 포장 수는 발송을 준비한 상자 수입니다.
- 상차 수는 차에 실은 상자 수입니다.

## 창고별 배송 건수

- 동부: 21건
- 서부: 17건

## 차량별 점수

| 차량 | 낮 (순위) | 밤 (순위) |
|---|---|---|
| Van-A | 9.405 (1위) | 3.120 (12위) |
| Van-B | 7.330 (8위) | 6.024 (3위) |

전체 차량을 기준으로 순위를 매겼습니다.`;

/** The words of an answer under the report of its results; `rich`, they may be drawn. */
function report(body = text, results = [totals, byArea, ranked], rich = true) {
  return (
    <ExplainedResults.Provider value={{ results, rich }}>
      <ModelMarkdown layout={AnswerReport} text={body} />
    </ExplainedResults.Provider>
  );
}

async function show(body = text, results?: Question[], rich?: boolean) {
  const view = render(report(body, results, rich));
  await waitFor(() => expect(view.container.querySelector('.model-md-waiting')).toBeNull());
  return view;
}

test('a list and two ranks are drawn as the results have them, and the words stay a press away', async () => {
  const user = userEvent.setup();
  const { container, getByRole } = await show();
  expect(getByRole('region', { name: '설명' })).toContainElement(
    container.querySelector('.report-toolbar'),
  );
  // The figures stand in the report over it: they are not said again as figures here.
  expect(container.querySelector('.report-figures')).toBeNull();
  expect(container.querySelector('.report-bars')).toHaveTextContent(/동부.*21.*서부.*17/);
  const glossary = container.querySelector('details.report-glossary')!;
  expect(glossary).toHaveAttribute('open');
  await user.click(glossary.querySelector('summary')!);
  expect(glossary).not.toHaveAttribute('open');
  expect(glossary).toHaveTextContent('차에 실은 상자');
  expect(container.querySelector('.rank-flow')).toHaveTextContent('Van-A');
  expect(container).toHaveTextContent('전체 차량을 기준으로');

  const original = container.querySelector<HTMLButtonElement>('.report-views button:last-child')!;
  original.focus();
  await user.keyboard('{Enter}');
  expect(container.querySelector('.report-bars')).toBeNull();
  expect(container.querySelector('table')).toHaveTextContent('3.120 (12위)');
  expect(container.querySelector('table')).toHaveTextContent('7.330 (8위)');
  expect(container).toHaveTextContent('동부: 21건');
  await user.click(container.querySelector('.report-views button:first-child')!);
  expect(container.querySelector('.report-bars')).toBeInTheDocument();
});

test.each([
  ['different number', text.replace('21건', '22건')],
  ['different measure', text.replace('배송 건수', '포장 건수')],
  ['different units', text.replace('21건', '21회')],
  ['duplicate key', text.replace('동부:', '서부:')],
  ['mixed formatting', text.replace('21건', '**21**건')],
])('keeps the written list for %s', async (_, body) => {
  const { container } = await show(body);
  expect(container.querySelector('.report-bars')).toBeNull();
  expect(container.querySelector('.report-views')).toBeInTheDocument();
  expect(container).toHaveTextContent('서부: 17건');
});

test('two matching sources are ambiguous and a change in results removes stale evidence', async () => {
  const { container, rerender } = await show();
  expect(container.querySelector('.report-bars')).toBeInTheDocument();
  rerender(report(text, [totals, byArea, { ...byArea, id: 'other' }, ranked]));
  expect(container.querySelector('.report-bars')).toBeNull();
  expect(container).toHaveTextContent('서부: 17건');
  rerender(report(text, [byArea, ranked]));
  expect(container.querySelector('details.report-glossary')).toBeNull();
  expect(container).toHaveTextContent('차에 실은 상자');
});

test('under a result told with a reservation nothing is drawn from the words, nor a table written again', async () => {
  const { container } = await show(text, undefined, false);
  expect(container.querySelector('.report-bars, .rank-flow, .report-views')).toBeNull();
  expect(container.querySelector('.report-source')).toHaveTextContent('서부: 17건');
  expect(container.querySelector('table')).toHaveTextContent('3.120 (12위)');
});

test('one ambiguous rank keeps the entire original table', async () => {
  const { container } = await show(text.replace('8위', '8회'));
  expect(container.querySelector('.rank-flow')).toBeNull();
  expect(container.querySelector('table')).toHaveTextContent('3.120 (12위)');
  expect(container.querySelector('table')).toHaveTextContent('7.330 (8회)');
});

test('the report and the original both use the safe markdown renderer', async () => {
  const user = userEvent.setup();
  const body =
    text.replace('Van-A', '[Van-A](https://fleet.example/runs)') +
    '\n\n![chart](https://bad.example/track.png) [blocked](javascript:alert(1)) <img src="https://bad.example/i.png">';
  const { container } = await show(body);
  const safe = () => {
    expect(container.querySelector('img, script, [src], iframe, object')).toBeNull();
    expect(container.innerHTML).not.toMatch(/bad\.example|javascript:/);
    expect(container).toHaveTextContent('blocked');
    expect(container.querySelector('table a')).toHaveAttribute(
      'href',
      'https://fleet.example/runs',
    );
    expect(container.querySelector('table a')).toHaveAttribute(
      'rel',
      'noopener noreferrer nofollow',
    );
    expect(container.querySelector('.rank-flow')).toBeNull();
  };
  safe();
  await user.click(container.querySelector('.report-views button:last-child')!);
  safe();
});

test('ordinary prose or a single section has no extra controls', async () => {
  const { container, rerender } = await show('일반적인 **답변**입니다.');
  expect(container.querySelector('strong')).toHaveTextContent('답변');
  expect(container.querySelector('.report-views')).toBeNull();
  rerender(report('운송 실적입니다.\n\n## 차량별 점수\n\n|차량|점수|\n|---|---|\n|Van-A|7.330|'));
  expect(container.querySelector('.report-views')).toBeNull();
  expect(container.querySelector('table')).toHaveTextContent('7.330');
});

test('selecting a row keeps its two original ranks together until Escape or a table view', async () => {
  const user = userEvent.setup();
  const { getAllByRole, getByRole, container } = await show();
  const endpoints = getAllByRole('button', { name: /Van-A.*9\.405.*1위.*3\.120.*12위/ });
  expect(endpoints).toHaveLength(2);
  await user.click(endpoints[0]);
  for (const point of endpoints) expect(point).toHaveAttribute('aria-pressed', 'true');
  await user.hover(getAllByRole('button', { name: /Van-B/ })[0]);
  for (const point of endpoints) expect(point).toHaveAttribute('data-active', 'true');
  expect(container.querySelector('.rank-focus')).toHaveTextContent('1위 → 12위');
  await user.keyboard('{Escape}');
  for (const point of endpoints) expect(point).toHaveAttribute('aria-pressed', 'false');
  await user.click(getByRole('button', { name: '표' }));
  expect(getByRole('table')).toHaveTextContent('3.120 (12위)');
  expect(container.querySelector('.report-bars')).toBeInTheDocument();
  expect(container.querySelector('.rank-flow')).toBeNull();
});

test('the same markdown under no report keeps its ordinary table and list', async () => {
  const { container, rerender } = await show();
  rerender(<ModelMarkdown layout={AnswerReport} text={text} />);
  expect(container.querySelector('.report-toolbar, .report-views')).toBeNull();
  expect(container.querySelector('table')).toHaveTextContent('3.120 (12위)');
  expect(container).toHaveTextContent('서부: 17건');
});

test('a single changed source rank keeps both original rows in the table', async () => {
  const conflict = {
    ...ranked,
    answer: {
      ...ranked.answer!,
      rows: [['Van-A', '9.405', '1', '3.12', '11'], ranked.answer!.rows[1]],
    },
  };
  const { container, getByRole } = await show(text, [totals, byArea, conflict]);
  expect(container.querySelector('.rank-flow')).toBeNull();
  expect(getByRole('table')).toHaveTextContent('3.120 (12위)');
  expect(getByRole('table')).toHaveTextContent('6.024 (3위)');
});

test('selecting one segment leaves every count visible and changing the total restores bars', async () => {
  const user = userEvent.setup();
  const makeTotals = (sum: string) =>
    result('both', ['배송 건수', '포장 수'], [[sum, '38']], {
      spec: {
        dimensions: [],
        period: null,
        reason: '',
        measures: ['배송 건수', '포장 수'].map((label) => ({
          label,
          metric: label,
          divide_by: null,
        })),
      },
    });
  const message = text.replace(/\*\*계산 기준\*\*[\s\S]*?## 창고/, '## 창고');
  const { container, rerender } = await show(message, [makeTotals('38'), byArea, ranked]);
  const wheel = container.querySelector('.report-wheel')!;
  expect(wheel).toHaveTextContent('배송 건수38');
  const first = container.querySelector('.report-key button')!;
  await user.click(first);
  expect(first).toHaveAttribute('aria-pressed', 'true');
  expect(wheel.querySelectorAll('[data-muted]')).toHaveLength(1);
  expect(container.querySelector('.report-key')).toHaveTextContent(/동부.*21건.*서부.*17건/);
  await user.keyboard('{Escape}');
  expect(first).toHaveAttribute('aria-pressed', 'false');
  rerender(report(message, [makeTotals('39'), byArea, ranked]));
  expect(container.querySelector('.report-wheel')).toBeNull();
  expect(container.querySelector('.report-bars')).toHaveTextContent('동부21건');
});

test('the same amount with another denominator, origin, scope or no calculation basis is not made the total of the bars', async () => {
  const label = '배송 건수';
  const single = result('all', [label, measures[0]], [['38', '10']], {
    spec: {
      ...totals.answer!.spec!,
      measures: [...byArea.answer!.spec!.measures, totals.answer!.spec!.measures[0]],
    },
  });
  const body = text.replace(/\*\*계산 기준\*\*[\s\S]*?## 창고/, '## 창고');
  const { container, rerender } = await show(body, [single, byArea, ranked]);
  expect(container.querySelector('.report-wheel')).toHaveTextContent('38');
  const spec = byArea.answer!.spec!;
  const [measure] = spec.measures;
  for (const other of [
    null,
    { ...spec, measures: [{ ...measure, divide_by: 'drivers' }] },
    { ...spec, measures: [{ ...measure, metric: 'dispatch_count' }] },
    { ...spec, filters: [{ table: 'dispatch', column: 'verified', op: '=', value: 'yes' }] },
    { ...spec, period: { start: '2026-11-01', end: '2026-11-30' } },
    { ...spec, top: { n: 2, lowest: false } },
  ]) {
    rerender(
      report(body, [single, { ...byArea, answer: { ...byArea.answer!, spec: other } }, ranked]),
    );
    expect(container.querySelector('.report-wheel')).toBeNull();
    expect(container.querySelector('.report-bars')).toHaveTextContent('동부21건');
  }
});

test('a percent result cannot substantiate a list of unscaled counts', async () => {
  const { container } = await show(text, [
    totals,
    { ...byArea, answer: { ...byArea.answer!, column_readings: ['', 'percent'] } },
    ranked,
  ]);
  expect(container.querySelector('.report-bars')).toBeNull();
  expect(container).toHaveTextContent('동부: 21건');
});

test('a table the report has drawn already waits folded where the reply wrote it, by its number', async () => {
  const table = (rows: string[][]) =>
    [ranked.answer!.columns, Array(5).fill('---'), ...rows]
      .map((row) => `| ${row.join(' | ')} |`)
      .join('\n');
  const above = reportTables([byArea, ranked]);
  const saying = async (rows: string[][]) => {
    const { container } = render(
      <DrawnTables.Provider value={above}>
        {report(`두 결과입니다.\n\n${table(rows)}\n\n이상입니다.`, [byArea, ranked])}
      </DrawnTables.Provider>,
    );
    await waitFor(() => expect(container.querySelector('.model-md-waiting')).toBeNull());
    return container;
  };
  const rows = ranked.answer!.rows as string[][];
  const same = await saying(rows);
  const fold = same.querySelector('details.repeated-table')!;
  expect(fold.querySelector('summary')).toHaveTextContent('위 결과 02의 표와 같은 내용');
  expect(fold).not.toHaveAttribute('open');
  expect(fold.querySelectorAll('tbody tr')).toHaveLength(2);
  expect(fold.previousElementSibling).toHaveTextContent('두 결과입니다.');
  expect(fold.nextElementSibling).toHaveTextContent('이상입니다.');
  // Written to other digits it is another table: it is shown.
  const rounded = await saying(rows.map((row) => row.map((c) => (c === '9.405' ? '9.4' : c))));
  expect(rounded.querySelector('details.repeated-table')).toBeNull();
  expect(rounded.querySelector('table')).toHaveTextContent('9.4');
});
