import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import type { AgentTurn } from '../../lib/agentChat';
import type { Answer, Question } from '../../lib/questions';
import { AgentExchange } from './AgentExchange';
import type { SlotActions } from './AnswerSlot';
import { CalculationResults, canSummarize } from './CalculationResults';
import { exchangesOf, type Exchange } from './agent-thread';
import { conversationProgress } from './conversation-progress';

function completed() {
  const message = '네 지점의 합계를 비교했습니다.';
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
      columns: ['지역', '금액'],
      rows: [
        [id, '12'],
        [id, '14'],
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
  reply: vi.fn(),
  remember: vi.fn(),
  verify: vi.fn(),
  openKnowledge: vi.fn(),
  ask: vi.fn(),
  discuss: vi.fn(),
  resume: vi.fn(),
};

test('one finished reply leads with its prose and one disclosure for four tables', async () => {
  const user = userEvent.setup();
  const { question, turn, results } = completed();
  const [exchange] = exchangesOf([question, ...results], [turn]);
  const fold = canSummarize(exchange, progress(exchange));
  expect(fold).toBe(true);
  render(
    <AgentExchange
      exchange={exchange}
      summaryResults={fold ? exchange.results : undefined}
      replying={false}
      canEdit={false}
      suggestions={[]}
      snapshot={undefined}
      act={actions}
    />,
  );
  const prose = await screen.findByText(question.answer!.message);
  const toggle = screen.getByRole('button', { name: /계산 결과 4개와 근거/ });
  expect(prose).toBeVisible();
  expect(prose.compareDocumentPosition(toggle) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(toggle).toHaveTextContent('직접 SQL 포함');
  expect(toggle).toHaveAttribute('aria-expanded', 'false');
  expect(screen.queryByRole('table')).toBeNull();
  const panel = document.getElementById(toggle.getAttribute('aria-controls')!)!;
  expect(panel).not.toBeVisible();
  await user.click(toggle);
  expect(toggle).toHaveAttribute('aria-expanded', 'true');
  expect(panel).toBeVisible();
  expect(screen.getAllByRole('table')).toHaveLength(4);
  await user.click(toggle);
  expect(screen.queryByRole('table')).toBeNull();
  expect(screen.getAllByText(question.answer!.message)).toHaveLength(1);
});

test.each(['keyboard', 'pointer'])(
  'keep an early result open after %s interaction',
  async (kind) => {
    const user = userEvent.setup();
    const view = (fold: boolean) => (
      <CalculationResults fold={fold} results={completed().results} basis={<span>계산 기준</span>}>
        <button>상세 조회</button>
      </CalculationResults>
    );
    const { rerender } = render(view(false));
    const original = screen.getByRole('button', { name: '상세 조회' });
    if (kind === 'keyboard') await user.tab();
    else await user.pointer({ target: original, keys: '[MouseLeft]' });
    rerender(view(true));
    expect(screen.getByRole('button', { name: '상세 조회' })).toBe(original);
    expect(screen.getByRole('button', { name: /계산 결과/ })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
    expect(screen.getByText('계산 기준')).toBeVisible();
  },
);

test.each(['failed', 'cancelled', 'needs_clarification', 'running', 'not_answerable'] as const)(
  'a %s sibling prevents folding the remaining results',
  (status) => {
    const reply = completed();
    reply.results[1].status = status;
    expect(canSummarize(reply, progress(reply))).toBe(false);
  },
);

test('a partial family, missing prose or access change cannot be folded', () => {
  const reply = completed();
  const full = progress(reply)!;
  const partial = { ...reply, results: reply.results.slice(1) };
  expect(canSummarize(reply)).toBe(false);
  expect(canSummarize(partial, full)).toBe(false);
  expect(canSummarize(partial, progress(partial))).toBe(false);
  reply.question.answer!.message = '  ';
  expect(canSummarize(reply, full)).toBe(false);
  reply.question.answer!.message = '완료';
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

test('a single table and a group of scalar answers stay in the thread', () => {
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

test('show the number of checks beside the folded tables without counting repaired attempts', () => {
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
  const fold = canSummarize(reply, progress(reply));
  expect(fold).toBe(true);
  render(
    <CalculationResults fold={fold} results={reply.results}>
      <span>원본</span>
    </CalculationResults>,
  );
  expect(screen.getByRole('button', { name: /계산 결과/ })).toHaveTextContent('확인할 점 1');
  expect(screen.getByText('원본')).not.toBeVisible();
});

test('a saved explanation with only the headings keeps the actual results in sight', () => {
  const reply = completed();
  reply.question.answer!.message = '비교\n\n|지역|금액|\n|---|---:|\n\n추가 설명';
  expect(canSummarize(reply, progress(reply))).toBe(false);
  reply.question.answer!.message = '지역 | 금액\n--- | ---:\n동부 | 12';
  expect(canSummarize(reply, progress(reply))).toBe(true);
});
