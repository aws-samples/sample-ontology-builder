import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import type { AgentTurn } from '../../lib/agentChat';
import type { Answer, Question } from '../../lib/questions';
import { AgentExchange } from './AgentExchange';
import type { SlotActions } from './AnswerSlot';
import { canSummarize, reportsAll, ResultActions } from './CalculationResults';
import { exchangesOf, type Exchange } from './agent-thread';
import { conversationProgress } from './conversation-progress';

function completed() {
  const message = [
    '네 지점의 합계를 비교했습니다.',
    '',
    '| 지역 | east | west | north | south |',
    '|---|---|---|---|---|',
    '| 상반기 | 12 | 12 | 12 | 12 |',
    '| 하반기 | 14 | 14 | 14 | 14 |',
  ].join('\n');
  const parent: Question = {
    id: 'turn',
    conversation_id: 'c',
    question: '지점별 분석',
    asked_at: '2026-01-10T00:00:00Z',
    finished_at: '2026-01-10T00:00:09Z',
    status: 'chat',
    error: '',
    term_answer: null,
    knowledge_added: null,
    answer: {
      question: '지점별 분석',
      status: 'chat',
      message,
      columns: [],
      rows: [],
      spec: null,
      sql: '',
      notes: [],
      clarification: null,
      knowledge_version: 1,
      scanned_bytes: 0,
      elapsed_ms: {},
    },
  };
  const results = ['east', 'west', 'north', 'south'].map((id, i): Question => ({
    ...parent,
    id,
    question: id,
    agent_turn_id: parent.id,
    status: 'answered',
    answer: {
      ...parent.answer!,
      question: id,
      status: 'answered',
      engine: i === 3 ? 'direct' : 'queryspec',
      sql: 'SELECT location, amount FROM totals',
      message: '',
      columns: ['지역', id],
      rows: [
        ['상반기', '12'],
        ['하반기', '14'],
      ],
    },
  }));
  const turn: AgentTurn = {
    id: parent.id,
    conversation_id: parent.conversation_id,
    created_at: parent.asked_at,
    finished_at: parent.finished_at,
    status: 'completed',
    cancel_requested: false,
    model_id: 'test',
    calls: [],
    question_ids: results.map((q) => q.id),
    model_calls: 1,
    input_tokens: 0,
    output_tokens: 0,
    model_usd: 0,
    withheld: '',
  };
  return { question: parent, turn, results };
}

function progress({ question, turn, results }: Exchange) {
  return conversationProgress([question, ...results], turn ? [turn] : [], question);
}

const actions: SlotActions = {
  trace: vi.fn(),
  untrace: vi.fn(),
  openDesk: vi.fn(),
  openResults: vi.fn(),
  reply: vi.fn(),
  remember: vi.fn(),
  verify: vi.fn(),
  openKnowledge: vi.fn(),
  ask: vi.fn(),
  discuss: vi.fn(),
  resume: vi.fn(),
};

test('a finished reply stands under the report of its results, and one line opens them one by one', async () => {
  const user = userEvent.setup();
  const { question, turn, results } = completed();
  const [exchange] = exchangesOf([question, ...results], [turn]);
  expect(canSummarize(exchange, progress(exchange))).toBe(true);
  render(
    <AgentExchange
      exchange={exchange}
      explains
      replying={false}
      canEdit={false}
      suggestions={[]}
      snapshot={undefined}
      act={actions}
    />,
  );
  const lead = question.answer!.message.split('\n')[0];
  const prose = await screen.findByText(lead);
  const report = screen.getByRole('region', { name: '분석 결과' });
  const open = screen.getByRole('button', { name: '계산 결과 4개와 근거' });
  const follows = (one: Element, other: Element) =>
    Boolean(one.compareDocumentPosition(other) & Node.DOCUMENT_POSITION_FOLLOWING);
  expect(within(report).getAllByRole('table')).toHaveLength(4);
  expect(within(report).getByRole('status')).toHaveTextContent('결과 4개');
  expect(follows(report.querySelector('table')!, open)).toBe(true);
  expect(follows(open, prose)).toBe(true);
  expect(screen.getAllByText(lead)).toHaveLength(1);
  // How it was worked out is said, not pressed; nothing is laid open in the conversation.
  expect(screen.getByText('직접 SQL 포함').closest('button')).toBeNull();
  await user.click(open);
  expect(actions.openResults).toHaveBeenLastCalledWith(question.id, { view: 'result' });
  expect(screen.getAllByRole('table')).toHaveLength(5);
});

test('a result already read is the same one once the others and the reply have come', async () => {
  const { question, turn, results } = completed();
  const view = (exchange: Exchange) => (
    <AgentExchange
      exchange={exchange}
      explains={exchange.question.status === 'chat'}
      replying={false}
      canEdit={false}
      suggestions={[]}
      snapshot={undefined}
      act={actions}
    />
  );
  const { container, rerender } = render(
    view({
      question: { ...question, status: 'needs_clarification', answer: null },
      turn: { ...turn, status: 'waiting' },
      results: results.slice(1),
    }),
  );
  const [west, table] = ['', ' table'].map((of) =>
    container.querySelector(`[data-result-id="west"]${of}`),
  );
  expect(table).toBeVisible();
  rerender(view({ question, turn, results }));
  expect(await screen.findByText('네 지점의 합계를 비교했습니다.')).toBeVisible();
  expect(container.querySelector('[data-result-id="west"]')).toBe(west);
  expect(container.querySelector('[data-result-id="west"] table')).toBe(table);
  expect(
    [...container.querySelectorAll('[data-result-id]')].map((one) =>
      one.getAttribute('data-result-id'),
    ),
  ).toEqual(['east', 'west', 'north', 'south']);
});

test.each(['failed', 'cancelled', 'needs_clarification', 'running', 'not_answerable'] as const)(
  'beside a %s sibling nothing is drawn from the words',
  (status) => {
    const reply = completed();
    reply.results[1].status = status;
    expect(canSummarize(reply, progress(reply))).toBe(false);
  },
);

test('nor for a partial family, missing prose or a change of access', () => {
  const reply = completed();
  const full = progress(reply)!;
  const partial = { ...reply, results: reply.results.slice(1) };
  expect(canSummarize(reply)).toBe(false);
  expect(canSummarize(partial, full)).toBe(false);
  expect(canSummarize(partial, progress(partial))).toBe(false);
  reply.question.answer!.message = '  ';
  expect(canSummarize(reply, full)).toBe(false);
  reply.question.answer!.message = completed().question.answer!.message;
  reply.turn.withheld = 'access.narrowed';
  expect(canSummarize(reply, full)).toBe(false);
  reply.turn.withheld = '';
  reply.results[2].withheld = 'access.narrowed';
  expect(canSummarize(reply, full)).toBe(false);
  reply.results[2].withheld = '';
  reply.results[2].cancel_requested = true;
  expect(canSummarize(reply, full)).toBe(false);
});

test.each([
  'answer.truncated',
  'answer.truncated_newest',
  'answer.rows_counted',
  'answer.rows_uncounted',
  'period.no_data',
  'period.no_data_before',
  'period.covered_until',
  'answer.figure_left_out',
  'across.figures_unmet',
  'told.assumed',
  'word.read_as',
  'word.read_by',
  'service.assumed',
  'join.parent_repeats',
  'membership.overlap',
  'membership.unclassified',
  'membership.subset_totals',
  'rows_in.partial',
  'rows_in.period_partial',
  'rows_in.range_partial',
  'defined.empty',
  'condition.holders',
  'window.rows_partial',
  'answer.asked_unshown',
  'document.route_conflict',
  'document.route_partial',
  'documents.evidence_partial',
])('the notice %s stays beside its result', (code) => {
  const reply = completed();
  reply.results[0].answer!.notes = [{ code, params: {}, text: '주의' }];
  expect(canSummarize(reply, progress(reply))).toBe(false);
});

const problematic: [string, Partial<Answer>][] = [
  ['empty', { rows: [] }],
  [
    'assumed term',
    {
      spec: {
        dimensions: [],
        measures: [],
        period: null,
        reason: '',
        assumed_terms: [{ term: 'area', meaning: 'district', refers: [] }],
      },
    },
  ],
  [
    'changed reporting period',
    {
      notes: [
        {
          code: 'period.counted_to_data',
          params: { start: '2026-01-01', end: '2026-01-31' },
          text: '다른 기간을 적용했습니다.',
        },
      ],
    },
  ],
  ['unconfirmed', { fallthrough: [{ engine: 'queryspec', kind: 'doubted', reason: 'check' }] }],
  ['refused', { refusal: { code: 'review.unresolved_empty' } }],
  ['choice', { clarification: { term: 'unit', question: 'Which unit?', options: [] } }],
  [
    'restricted population',
    {
      read: {
        knowledge_version: 1,
        tables: [],
        joins: [],
        joins_complete: true,
        rules: [],
        periods: [],
        filters: [],
        ratios: [],
        population: {
          kind: 'related_records_only',
          rows_from: { id: 'events', label: 'Events' },
          containing_records: { id: 'devices', label: 'Devices' },
        },
      },
    },
  ],
];
test.each(problematic)('a result flagged as %s stays in the thread', (_, change) => {
  const reply = completed();
  reply.results[0].answer = { ...reply.results[0].answer!, ...change };
  expect(canSummarize(reply, progress(reply))).toBe(false);
});

test('do not group one result or invalid scalar rows', () => {
  const reply = completed();
  expect(
    canSummarize(
      { ...reply, results: reply.results.slice(0, 1) },
      { ...progress(reply)!, answered: reply.results.slice(0, 1) },
    ),
  ).toBe(false);
  for (const { answer } of reply.results) answer!.rows = [['1']];
  expect(canSummarize(reply, progress(reply))).toBe(false);
});

test('a report has all there is of its request only where nothing of it stands elsewhere', () => {
  const reply = completed();
  const whole = progress(reply)!;
  expect(reportsAll(reply, whole)).toBe(true);
  expect(reportsAll(reply, undefined)).toBe(false);
  expect(reportsAll(reply, { ...whole, preparing: true })).toBe(false);
  // Asked again in another exchange, it may have failed there, or wait for its reader.
  const [other] = reply.results;
  for (const state of [
    'pending',
    'running',
    'failed',
    'cancelled',
    'unavailable',
    'unconfirmed',
    'answered',
  ] as const)
    expect(reportsAll(reply, { ...whole, [state]: [...whole[state], other] })).toBe(false);
  // One of its own that came back empty is told in the report as well, but is no figure.
  const [first, ...rest] = reply.results;
  const none = {
    ...reply,
    results: [{ ...first, answer: { ...first.answer!, rows: [] } }, ...rest],
  };
  expect(progress(none)!.empty).toHaveLength(1);
  expect(reportsAll(none, progress(none))).toBe(true);
  expect(canSummarize(none, progress(none))).toBe(false);
});

test('the number of checks is a way of its own to them, without counting repaired attempts', async () => {
  const user = userEvent.setup();
  const reply = completed();
  const first = reply.results[0].answer!;
  first.fallthrough = [
    { engine: 'queryspec', kind: 'doubted', sql: 'SELECT 1', reason: 'superseded' },
  ];
  first.notes = ['period.whole', 'answer.retried_empty'].map((code) => ({
    code,
    params: {},
    text: '',
  }));
  expect(canSummarize(reply, progress(reply))).toBe(true);
  const open = vi.fn();
  const { rerender } = render(<ResultActions results={reply.results} settled onOpen={open} />);
  const checks = screen.getByRole('button', { name: '확인할 점 1' });
  expect(checks.querySelector('button')).toBeNull();
  expect(checks.closest('button')).toBe(checks);
  await user.click(checks);
  expect(open).toHaveBeenLastCalledWith('checks');
  await user.click(screen.getByRole('button', { name: '계산 결과 4개와 근거' }));
  expect(open).toHaveBeenLastCalledWith('result');
  // While others are still counted it does not say how many there will be.
  rerender(<ResultActions results={reply.results.slice(0, 2)} settled={false} onOpen={open} />);
  expect(screen.getByRole('button', { name: '계산 결과와 근거' })).toBeVisible();
  rerender(<ResultActions results={[]} settled={false} onOpen={open} />);
  expect(screen.queryByRole('button')).toBeNull();
});

async function viewReport(exchange: Exchange) {
  const { container } = render(
    <AgentExchange
      exchange={exchange}
      explains
      suggestions={[]}
      replying={false}
      canEdit={false}
      act={actions}
      snapshot={undefined}
    />,
  );
  await waitFor(() => expect(container.querySelector('.model-md-waiting')).toBeNull());
  return container;
}

test.each([
  ['exchanged headings', '서울 | 8 | 12'],
  ['a different unit', '서울 | 12만 | 8'],
  ['a number in an identifier', '서울 | WH12 | 8'],
  ['links with hidden numbers', '서울 | 12 | [설명](#8)'],
  ['a changed exponent', '서울 | 12e3 | 8'],
])('show source cells for %s', async (_, row) => {
  const reply = completed();
  reply.results = reply.results.slice(0, 2);
  reply.turn.question_ids = reply.results.map((q) => q.id);
  for (const [index, result] of reply.results.entries()) {
    result.answer!.columns = ['지점', index === 0 ? '매출' : '비용'];
    result.answer!.rows = [
      ['서울', index === 0 ? '12' : '8'],
      ['부산', index === 0 ? '14' : '5'],
    ];
  }
  reply.question.answer!.message = [
    '집계 결과',
    '',
    '지점 | 매출 | 비용',
    '---|---|---',
    row,
    '부산 | 14 | 5',
  ].join('\n');
  const report = (await viewReport(reply)).querySelector('.stored-report')!;
  expect(report).toHaveTextContent(/서울12.*서울8/);
});

test.each([
  ['a different heading', '지역 | 금액\n--- | ---:\n상반기 | 12\n하반기 | 14'],
  [
    'an omitted column',
    '지역 | east | north | south\n---|---|---|---\n상반기|12|12|12\n하반기|14|14|14',
  ],
  ['hidden markdown', '<!--\n\n' + completed().question.answer!.message + '\n\n-->'],
  ['malformed headings', '비교\n\n|지역|금액|\n|---|---:|\n\n추가 설명'],
  ['no data', '네 지점의 합계를 비교했습니다.'],
  ['criterion numbers only', '**1. 경과 10일 이하**\n\n**2. 경과 20일 이상**'],
  ['a heading only', '월별 실적\n\n| 지역 | 건수 |\n| --- | --- |'],
  ['only words', '지역 | 상태\n--- | ---\n동부 | 완료\n서부 | 완료'],
  ['unrelated table of the same length', '고객 | 순위\n--- | ---\nKim | 1\nHeo | 2'],
  ['a partial table', '지역 | 잔액\n--- | ---\n서부 | 14'],
  ['a code sample', '```\n지역 | 잔액\n--- | ---\n동부 | 12\n서부 | 14\n```'],
  [
    'a second table missing its rows',
    '지역 | 잔액\n--- | ---\n동부 | 12\n서부 | 14\n\n기타 | 지출\n--- | ---',
  ],
])('retain the result tables for %s in the final message', async (_, message) => {
  const reply = completed();
  reply.question.answer!.message = message;
  expect((await viewReport(reply)).querySelector('.stored-report')).toBeVisible();
});

test('identical headers cannot identify two different scopes, even with a complete looking table', async () => {
  const reply = completed();
  const [first, second] = reply.results;
  second.answer!.columns = [...first.answer!.columns];
  second.answer!.rows[1][1] = '86';
  const { question, turn, results } = reply;
  const [exchange] = exchangesOf([question, ...results], [turn]);
  const { container } = render(
    <AgentExchange
      exchange={exchange}
      consolidated={{ resultIds: new Set(), conditionIds: new Set() }}
      snapshot={undefined}
      canEdit={false}
      replying={false}
      suggestions={[]}
      act={actions}
    />,
  );
  const panel = container.querySelector('[data-result-id="west"]')!;
  expect(panel.querySelector('h3')).toHaveTextContent('west');
  expect(panel.querySelector('table')).toBeVisible();
  expect(panel.querySelector('table')).toHaveTextContent('86');
  expect(container.querySelector('[data-result-id="east"] h3')).toHaveTextContent('east');
});

test.each([
  ['a different turn', { agent_turn_id: 'elsewhere' }],
  ['a projected result', { projection_scope: 'filtered' }],
  ['a different project', { project_id: 'another' }],
])('keep the tables separate with %s', (_, change) => {
  const reply = completed();
  const full = progress(reply);
  reply.results[0] = { ...reply.results[0], ...change };
  expect(canSummarize(reply, full)).toBe(false);
});

function documented() {
  const { results } = completed();
  const common = {
    about: '반품',
    kind: 'rule' as const,
    quote: 'N > 2',
    text: '반품 횟수가 2를 초과합니다.',
    document_id: 'returns',
    document: '반품 처리',
    segment: 0,
  };
  results[0].answer!.evidence = [common, { ...common, about: '반품 횟수', kind: 'metric' }];
  results[1].answer!.evidence = [
    common,
    { ...common, quote: 'N < 2', text: '반품 횟수가 2 미만입니다.' },
  ];
  results[2].answer!.evidence = [{ ...common, segment: 1 }];
  results[3].answer!.evidence = [{ ...common, document_id: 'other' }];
  return results;
}

const documentPanel = (results: Question[]) => <ResultActions results={results} settled />;

test('review the original passages once, then filter by calculation', async () => {
  const user = userEvent.setup();
  render(documentPanel(documented()));
  const button = screen.getByRole('button', { name: '문서 근거 4' });
  expect(screen.queryByText('N > 2')).toBeNull();
  await user.click(button);
  const modal = screen.getByRole('dialog');
  expect(modal.querySelectorAll('.answer-document')).toHaveLength(4);
  const shared = modal.querySelector('.answer-document')!;
  expect(shared).toHaveTextContent('반품 횟수');
  expect(shared.querySelectorAll('blockquote')).toHaveLength(1);
  await user.click(screen.getByText('관련 계산 2개'));
  expect(shared.querySelectorAll('li')).toHaveLength(2);
  const filter = screen.getByRole('combobox', { name: /계산별 보기/ });
  await user.selectOptions(filter, 'east');
  expect(modal.querySelectorAll('.answer-document')).toHaveLength(1);
  expect(modal).toHaveTextContent('N > 2');
  expect(modal).not.toHaveTextContent('N < 2');
  await user.selectOptions(filter, 'west');
  expect(modal.querySelectorAll('.answer-document')).toHaveLength(2);
  expect(modal).toHaveTextContent('N < 2');
  await user.click(screen.getByRole('button', { name: '닫기' }));
  await user.click(button);
  expect(screen.getByRole('combobox')).toHaveValue('');
});

test.each([
  ['withdrawn', { withheld: 'access.narrowed' }],
  ['cancelled', { cancel_requested: true }],
  ['pending', { status: 'running' as const }],
  ['missing', { answer: null }],
  ['another thread', { conversation_id: 'outside' }],
  ['another turn', { agent_turn_id: 'elsewhere' }],
  ['another project', { project_id: 'outside' }],
  ['projected', { projection_scope: 'limited' }],
])('an open document comparison disappears when a part is %s', async (_, patch) => {
  const results = documented();
  const { rerender } = render(documentPanel(results));
  await userEvent.click(screen.getByRole('button', { name: '문서 근거 4' }));
  expect(screen.getByRole('dialog')).toHaveTextContent('N < 2');
  rerender(documentPanel([{ ...results[0], ...patch }, ...results.slice(1)]));
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(screen.queryByText('N < 2')).toBeNull();
  expect(screen.queryByRole('button', { name: /문서 근거/ })).toBeNull();
});

test('the documents of one result among several are its own, read from the same line', async () => {
  const results = documented().map((question, i) =>
    i === 1 ? question : { ...question, answer: { ...question.answer!, evidence: [] } },
  );
  const { rerender } = render(documentPanel(results));
  await userEvent.click(screen.getByRole('button', { name: '문서 근거 2' }));
  expect(screen.getByRole('dialog')).toHaveTextContent('N < 2');
  expect(screen.queryByRole('combobox')).toBeNull();
  rerender(
    documentPanel([results[0], { ...results[1], answer: null, withheld: 'access.narrowed' }]),
  );
  expect(screen.queryByText('N < 2')).toBeNull();
});

test('documents being read stay as they are while other results arrive', async () => {
  const results = documented();
  const none = { ...results[2], answer: { ...results[2].answer!, evidence: [] } };
  const shown = () => screen.getByRole('dialog').querySelectorAll('.answer-document').length;
  const { rerender } = render(<ResultActions results={[results[0]]} settled={false} />);
  await userEvent.click(screen.getByRole('button', { name: '문서 근거 1' }));
  expect(shown()).toBe(1);
  // One that stands on others, then one that stands on none: neither is put among them.
  rerender(<ResultActions results={results.slice(0, 2)} settled={false} />);
  expect(shown()).toBe(1);
  expect(screen.queryByRole('combobox')).toBeNull();
  rerender(<ResultActions results={[results[0], results[1], none]} settled />);
  expect(shown()).toBe(1);
  await userEvent.click(screen.getByRole('button', { name: '닫기' }));
  await userEvent.click(screen.getByRole('button', { name: '문서 근거 2' }));
  expect(shown()).toBe(2);
  // What is read of a result goes with it at once.
  rerender(<ResultActions results={[results[2]]} settled />);
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(screen.getByRole('button', { name: '문서 근거 1' })).toBeVisible();
});

test('the documents are told apart by the numbers and titles their results have', async () => {
  const headings = new Map([
    ['east', { place: '02', text: '동부 반품' }],
    ['west', { place: '04' }],
  ]);
  const results = documented().slice(0, 2);
  render(<ResultActions results={results} settled headings={headings} />);
  await userEvent.click(screen.getByRole('button', { name: /문서 근거/ }));
  expect(screen.getAllByRole('option').map((one) => one.textContent)).toEqual([
    '전체',
    '02. 동부 반품',
    `04. ${results[1].question}`,
  ]);
});

test('version conflicts stay with the individual results', () => {
  const results = documented();
  const { rerender } = render(documentPanel(results));
  expect(screen.getByRole('button', { name: /문서 근거/ })).toBeVisible();
  const changed = { ...results[0], answer: { ...results[0].answer!, knowledge_version: 2 } };
  rerender(documentPanel([changed, ...results.slice(1)]));
  expect(screen.queryByRole('button', { name: /문서 근거/ })).toBeNull();
});

test('the actual results lead when the reply omits two tables with identical headers', async () => {
  const reply = completed();
  reply.question.answer!.message = '금액이 서로 다릅니다.';
  reply.results = reply.results.slice(0, 2);
  reply.turn.question_ids = reply.results.map(({ id }) => id);
  reply.results[0].question = '동부 출고 금액';
  reply.results[1].question = '서부 출고 금액';
  for (const { answer } of reply.results) answer!.columns = ['반기', '금액'];
  reply.results[1].answer!.rows[1][1] = '86';
  expect(canSummarize(reply, progress(reply))).toBe(true);
  const { container, rerender } = render(
    <AgentExchange
      exchange={reply}
      explains
      replying={false}
      canEdit={false}
      suggestions={[]}
      snapshot={undefined}
      act={actions}
    />,
  );
  const report = container.querySelector('.stored-report')!;
  expect(report).toBeVisible();
  const results = report.querySelectorAll('section');
  expect(results).toHaveLength(2);
  expect(results[0]).toHaveTextContent('동부 출고 금액');
  expect(results[0]).toHaveTextContent('14');
  expect(results[1]).toHaveTextContent('서부 출고 금액');
  expect(results[1]).toHaveTextContent('86');
  expect(screen.getAllByRole('table')).toHaveLength(2);
  expect(await screen.findByText('금액이 서로 다릅니다.')).toBeVisible();
  const closed = { ...reply, question: { ...reply.question, withheld: 'access' as const } };
  expect(canSummarize(closed, progress(closed))).toBe(false);
  rerender(
    <AgentExchange
      exchange={closed}
      replying={false}
      canEdit={false}
      suggestions={[]}
      snapshot={undefined}
      act={actions}
    />,
  );
  expect(container.querySelector('.stored-report')).toBeNull();
  expect(container).not.toHaveTextContent('86');
});

test('a partial answer and a very large result both stay with their individual controls', () => {
  const reply = completed();
  const full = progress(reply);
  const answer = reply.results[0].answer!;
  answer.notes = [{ code: 'answer.truncated', params: {}, text: 'cut' }];
  expect(canSummarize(reply, full)).toBe(false);
  answer.notes = [];
  answer.rows = Array.from({ length: 100 }, (_, i) => [String(i), String(i)]);
  expect(canSummarize(reply, full)).toBe(false);
});

test('show two differently scoped single numbers even if the writer only gave the difference', () => {
  const exchange = completed();
  exchange.results = exchange.results.slice(0, 2);
  exchange.turn.question_ids = exchange.results.map(({ id }) => id);
  exchange.question.answer!.message = 'The difference is seven.';
  for (const [index, { answer }] of exchange.results.entries()) {
    answer!.columns = ['Cartons'];
    answer!.rows = [[String(45 + 7 * index)]];
  }
  expect(canSummarize(exchange, progress(exchange))).toBe(true);
  const { container } = render(
    <AgentExchange
      exchange={exchange}
      explains
      suggestions={[]}
      replying={false}
      canEdit={false}
      act={actions}
      snapshot={undefined}
    />,
  );
  const sections = container.querySelectorAll('.stored-report-result');
  expect(sections[0]).toHaveAccessibleName(/east/);
  expect(sections[1]).toHaveAccessibleName(/west/);
  expect(sections[0]).toHaveTextContent(/east.*Cartons.*45/);
  expect(sections[1]).toHaveTextContent(/west.*Cartons.*52/);
});

test('fold only harmless prose spacing in citations, preserving notation and the source quote', async () => {
  const user = userEvent.setup();
  const results = documented();
  const item = results[0].answer!.evidence![0];
  const quotes = ['Keep  these rows.', 'Keep these rows', 'P = 1.5', 'P = 15', "'a b'", "'a  b'"];
  results[0].answer!.evidence = quotes.map((quote) => ({ ...item, quote, text: quote }));
  for (const question of results.slice(1))
    question.answer!.evidence = [results[0].answer!.evidence![1]];
  render(documentPanel(results));
  await user.click(screen.getByRole('button', { name: '문서 근거 5' }));
  const modal = screen.getByRole('dialog');
  expect(modal.querySelectorAll('.answer-document')).toHaveLength(5);
  expect(modal.querySelector('blockquote')?.textContent).toBe('Keep  these rows.');
});

test('the report has every column of a result, whichever of them the words leave out', async () => {
  const reply = completed();
  reply.results = reply.results.slice(0, 2);
  reply.turn.question_ids = reply.results.map((q) => q.id);
  const [sales, stock] = reply.results;
  sales.answer!.columns = ['지점', '담당자', '매출'];
  sales.answer!.rows = [
    ['서울', 'A-001', '12'],
    ['부산', 'B-310', '14'],
  ];
  stock.answer!.columns = ['지점', '재고'];
  stock.answer!.rows = [
    ['서울', '4'],
    ['부산', '7'],
  ];
  reply.question.answer!.message = [
    '전체 기간 기준입니다.',
    '',
    '## 실적',
    '',
    '| 지점 | 매출 |',
    '|---|---|',
    '| 서울 | 12 |',
    '| 부산 | 14 |',
    '',
    '## 재고',
    '',
    '| 지점 | 재고 |',
    '|---|---|',
    '| 서울 | 4 |',
    '| 부산 | 7 |',
  ].join('\n');
  const view = await viewReport(reply);
  const [all, stocked] = view.querySelectorAll('.stored-report table');
  expect(all).toHaveTextContent(/지점담당자매출서울A-00112부산B-31014/);
  expect(stocked).toHaveTextContent(/지점재고서울4부산7/);
  // Of the two tables in the words, only the one the report has as it is waits folded.
  const folds = view.querySelectorAll('.report-explanation details.repeated-table');
  expect(folds).toHaveLength(1);
  expect(folds[0].querySelector('summary')).toHaveTextContent('위 결과 02의 표와 같은 내용');
});

test('when a translated answer is pending, show the results regardless of the source wording', async () => {
  const reply = completed();
  reply.question.response_language = 'en';
  expect((await viewReport(reply)).querySelector('.stored-report')).toHaveTextContent(/상반기12/);
});

function paired() {
  const reply = completed();
  reply.results = reply.results.slice(0, 2);
  reply.turn.question_ids = reply.results.map(({ id }) => id);
  const [sales, costs] = reply.results;
  sales.question = '1월 매출';
  sales.answer!.columns = ['지점', '매출'];
  sales.answer!.rows = [
    ['서부', '12'],
    ['동부', '14'],
  ];
  costs.question = '1월 비용';
  costs.answer!.columns = ['지점', '비용'];
  costs.answer!.rows = [
    ['서부', '8'],
    ['동부', '5'],
  ];
  return reply;
}

const monthly = '|지점|매출|비용|\n|---|---|---|\n|서부|12|8|\n|동부|14|5|';
const reportBody = (rows: string) =>
  ['지점별 결과입니다.', '## 월계', rows, '## 기준', '전체 지점 기준입니다.'].join('\n\n');

test('a table in the words that puts two results together is shown beside both of them', async () => {
  const reply = paired();
  reply.question.answer!.message = reportBody(monthly);
  const view = await viewReport(reply);
  expect(view.querySelectorAll('.stored-report-result')).toHaveLength(2);
  expect(view.querySelector('.report-explanation table')).toHaveTextContent(/서부128.*동부145/);
  expect(view.querySelector('.report-explanation details')).toBeNull();
});

test.each([
  ['plain', '|지점|매출|비용|추정액|\n|---|---|---|---|\n|서부|12|8|731|\n|동부|14|5|826|'],
  [
    'compact',
    reportBody(
      '|지점|매출|비용|합계|매출(원)|\n|---|---|---|---|---|\n|서부|12|8|20|731|\n|동부|14|5|19|826|',
    ),
  ],
  [
    'conflicting siblings',
    '## 매출\n\n|지점|매출|\n|---|---|\n|서부|12|\n|동부|14|\n\n## 비용\n\n|지점|비용|매출|\n|---|---|---|\n|서부|8|731|\n|동부|5|826|',
  ],
])('an unsupported column cannot replace either source in %s markdown', async (_, table) => {
  const reply = paired();
  reply.question.answer!.message = '결과입니다.\n\n' + table;
  const view = await viewReport(reply);
  const originals = view.querySelectorAll('.stored-report-result');
  expect(originals).toHaveLength(2);
  expect(originals[0]).toHaveTextContent(/1월 매출.*서부12.*동부14/);
  expect(originals[1]).toHaveTextContent(/1월 비용.*서부8.*동부5/);
  expect(view.querySelector('.report-table-compact')).toBeNull();
});

test('matching row positions do not relate accounts to branches', async () => {
  const reply = paired();
  const account = reply.results[1];
  account.question = '전사 계좌 잔액';
  account.answer!.columns = ['계좌', '잔액'];
  account.answer!.rows = [
    ['P87', '8'],
    ['P55', '5'],
  ];
  reply.question.answer!.message = reportBody(
    '|지점|매출|계좌|잔액|\n|---|---|---|---|\n|서부|12|P87|8|\n|동부|14|P55|5|',
  );
  const report = (await viewReport(reply)).querySelector('.stored-report')!;
  expect(report).toHaveTextContent(/1월 매출.*서부12.*전사 계좌 잔액.*P878/);
});

test('one source cannot adopt a projected copy of a different result', async () => {
  const reply = paired();
  const [sales, costs] = reply.results;
  sales.answer!.columns.push('담당자');
  sales.answer!.rows[0].push('A');
  sales.answer!.rows[1].push('B');
  costs.question = '2월 매출';
  costs.answer!.columns = ['지점', '매출'];
  costs.answer!.rows = [
    ['서부', '12'],
    ['동부', '14'],
  ];
  reply.question.answer!.message = reportBody('|지점|매출|\n|---|---|\n|서부|12|\n|동부|14|');
  const report = (await viewReport(reply)).querySelector('.stored-report')!;
  expect(report).toHaveTextContent(/1월 매출.*서부12A.*2월 매출.*서부12/);
});

test.each(['만', '달러', '건'])(
  'a list suffix %s cannot change a returned amount',
  async (suffix) => {
    const reply = paired();
    reply.question.answer!.message = [
      '결과입니다.',
      '## 지점별 매출',
      '- 서부: 12' + suffix + '\n- 동부: 14' + suffix,
      '## 비용',
      '|지점|비용|\n|---|---|\n|서부|8|\n|동부|5|',
    ].join('\n\n');
    const view = await viewReport(reply);
    expect(view.querySelector('.report-bars')).toBeNull();
    expect(view.querySelector('.stored-report')).toHaveTextContent(/서부12.*동부14/);
    expect(view).toHaveTextContent('서부: 12' + suffix);
  },
);

test('ordinary unscaled counts remain a chart with the exact source integers', async () => {
  const reply = paired();
  reply.results[0].answer!.columns[1] = '주문 수';
  reply.question.answer!.message = [
    '결과입니다.',
    '## 지점별 주문 수',
    '- 서부: 12\n- 동부: 14',
    '## 비용',
    '|지점|비용|\n|---|---|\n|서부|8|\n|동부|5|',
  ].join('\n\n');
  const view = await viewReport(reply);
  expect(view.querySelector('.report-bars')).toHaveTextContent(/서부12.*동부14/);
  expect(view.querySelector('.stored-report')).toHaveTextContent(/서부12.*동부14/);
});

test.each(['period', 'group', 'repeat', 'condition'])(
  'separate results keep their own scope for a conflicting %s',
  async (reason) => {
    const reply = paired();
    const [sales, costs] = reply.results;
    reply.question.answer!.message = reportBody(monthly);
    if (reason === 'condition') {
      costs.question = '2월 비용';
    } else if (reason === 'repeat') {
      for (const item of reply.results) item.answer!.rows[1][0] = '서부';
      reply.question.answer!.message = reportBody(monthly.replace('동부', '서부'));
    } else {
      for (const item of [sales, costs]) {
        const other = item === costs;
        const column = reason === 'group' && other ? 'account' : 'office';
        item.answer!.spec = {
          reason: '',
          dimensions: [{ label: '지점', table: 'sales', column, time_grain: null }],
          measures: [{ metric: 'amount', label: item.answer!.columns[1], divide_by: null }],
          period: reason === 'period' && other ? { start: '2026-02-01', end: '2026-02-28' } : null,
        };
      }
    }
    expect((await viewReport(reply)).querySelectorAll('.stored-report-result')).toHaveLength(2);
  },
);

test('an explicit count can retain its counter but a sum cannot inherit it from prose', async () => {
  const reply = paired();
  reply.question.answer!.message = [
    '결과입니다.',
    '## 지점별 처리 건수',
    '- 서부: 12건\n- 동부: 14건',
    '## 비용',
    '|지점|비용|\n|---|---|\n|서부|8|\n|동부|5|',
  ].join('\n\n');
  const answer = reply.results[0].answer!;
  answer.columns[1] = '처리 건수';
  answer.spec = {
    reason: '',
    dimensions: [{ label: '지점', table: 'orders', column: 'office', time_grain: null }],
    measures: [{ metric: null, label: '처리 건수', divide_by: null, aggregation: 'count' }],
    period: null,
  };
  expect((await viewReport(reply)).querySelector('.report-bars')).toHaveTextContent('서부12건');
  answer.spec.measures[0].aggregation = 'sum';
  const conflicting = await viewReport(reply);
  expect(conflicting.querySelector('.report-bars')).toBeNull();
  expect(conflicting.querySelector('.stored-report')).toHaveTextContent(/서부12.*동부14/);
});

test('long paired trends keep the cell budget, availability and access checks', () => {
  const { question, turn, results } = completed();
  const pair = results.slice(0, 2);
  turn.question_ids = pair.map((q) => q.id);
  for (const q of pair) {
    const a = q.answer!;
    a.columns[0] = 'Week';
    a.column_schema = { version: 1, columns: [{ role: 'dimension' }, { role: 'measure' }] };
    a.column_types = ['date', 'bigint'];
    a.spec = {
      dimensions: [{ table: 'sales', column: 'date', label: 'Week', time_grain: 'week' }],
      measures: [{ label: q.id, metric: q.id, divide_by: null }],
      period: null,
      reason: '',
    };
    a.rows = Array.from({ length: 76 }, (_, i) => [
      new Date(Date.UTC(2024, 0, 1 + i * 7)).toISOString().slice(0, 10),
      String(i),
    ]);
  }
  const allowed = () => {
    const [exchange] = exchangesOf([question, ...pair], [turn]);
    return canSummarize(exchange, progress(exchange));
  };
  expect(allowed()).toBe(false);
  pair.forEach((q) => q.answer!.rows.pop());
  expect(allowed()).toBe(true);
  pair[0].answer!.notes.push({ code: 'answer.truncated', params: {}, text: 'partial' });
  expect(allowed()).toBe(false);
  pair[0].answer!.notes.pop();
  pair[1].answer!.spec!.dimensions[0].column = 'shipped';
  expect(allowed()).toBe(false);
  pair[1].answer!.spec!.dimensions[0].column = 'date';
  pair[1].withheld = 'restricted';
  expect(allowed()).toBe(false);
});
