import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import type { AgentTurn } from '../../lib/agentChat';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { Answer, Question } from '../../lib/questions';
import { AgentExchange } from './AgentExchange';
import type { SlotActions } from './AnswerSlot';
import { RequestResults } from './RequestResults';
import { exchangesOf } from './agent-thread';
import { conversationProgress } from './conversation-progress';
import { orderRequestResults, requestResultGroups, requestResults } from './request-results';

const answer = (id: string, empty = false): Answer => ({
  question: id,
  status: 'answered',
  spec: null,
  sql: `SELECT id FROM ${id.replaceAll('-', '_')}`,
  columns: [`${id} record`],
  rows: empty ? [] : [[`${id} value`]],
  notes: [],
  message: `${id} explanation`,
  clarification: null,
  knowledge_version: 5,
  elapsed_ms: {},
  scanned_bytes: 0,
});
const q = (id: string, fields: Partial<Question> = {}): Question => ({
  id,
  conversation_id: 'c',
  question: id,
  asked_at: '2026-11-01T00:00:00Z',
  finished_at: '2026-11-01T00:00:01Z',
  status: 'answered',
  answer: answer(id),
  error: '',
  term_answer: null,
  knowledge_added: null,
  ...fields,
});
const t = (id: string, question_ids: string[], minute: string): AgentTurn => ({
  id,
  conversation_id: 'c',
  status: 'completed',
  cancel_requested: false,
  created_at: `2026-11-01T00:${minute}:00Z`,
  finished_at: `2026-11-01T00:${minute}:01Z`,
  model_id: 'test',
  calls: [],
  question_ids,
  model_calls: 1,
  input_tokens: 0,
  output_tokens: 0,
  model_usd: 0,
  withheld: '',
});
const reply = (question_id: string) => ({ question_id, option: 0, text: null });
const applied = { term: 'company', meaning: 'all customers' };
function family() {
  const questions = [
    q('request', { status: 'chat', parts: ['scope'] }),
    q('scope', { status: 'clarified', agent_turn_id: 'request' }),
    q('selected', {
      status: 'chat',
      parts: ['split'],
      term_answer: reply('scope'),
    }),
    q('split', {
      status: 'split',
      agent_turn_id: 'selected',
      term_answer: reply('scope'),
      parts: ['delta', 'alpha', 'bravo', 'charlie', 'echo'],
    }),
    ...['delta', 'alpha', 'bravo'].map((id) =>
      q(id, {
        status: 'clarified',
        parent_id: 'split',
        agent_turn_id: 'selected',
      }),
    ),
    ...['charlie', 'echo'].map((id) =>
      q(id, {
        parent_id: 'split',
        agent_turn_id: 'selected',
        applied_answer: applied,
      }),
    ),
    q('lookup', {
      status: 'chat',
      term_answer: reply('delta'),
      parts: ['delta-result', 'alpha-split', 'bravo-split'],
    }),
    q('delta-result', {
      agent_turn_id: 'lookup',
      term_answer: reply('delta'),
      applied_answer: applied,
    }),
    ...['alpha', 'bravo'].flatMap((id) => [
      q(`${id}-split`, {
        status: 'split',
        agent_turn_id: 'lookup',
        term_answer: reply(id),
        parts: [`${id}-eu`, `${id}-us`],
      }),
      ...['eu', 'us'].map((region) =>
        q(`${id}-${region}`, {
          parent_id: `${id}-split`,
          agent_turn_id: 'lookup',
          answer: answer(`${id}-${region}`, true),
          applied_answer: applied,
        }),
      ),
    ]),
  ];
  const turns = [
    t('request', ['scope'], '00'),
    t('selected', ['split', 'charlie', 'echo'], '01'),
    t('lookup', ['delta-result', 'alpha-split', 'bravo-split'], '02'),
  ];
  return { questions, turns };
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
const shared = {
  replying: false,
  canEdit: false,
  suggestions: [],
  snapshot: undefined,
  act: actions,
};
const expected = [
  'delta-result',
  'alpha-eu',
  'alpha-us',
  'bravo-eu',
  'bravo-us',
  'charlie',
  'echo',
];

test('all completed turns inherit original selected branch and region order, regardless of arrival', () => {
  const { questions, turns } = family();
  const reverse = [...questions].reverse();
  const plan = requestResults(reverse, turns, conversationProgress(reverse, turns))!;
  expect(plan.questions.map((item) => item.id)).toEqual(expected);
  expect(plan.questions[0]).toBe(questions.find((item) => item.id === 'delta-result'));
  expect(plan.conditions).toHaveLength(1);
  expect(plan.conditions[0].targets).toHaveLength(7);
  expect(questions.map((item) => item.id)).not.toEqual(reverse.map((item) => item.id));
});

test('nothing is extracted during selection, background work or the final public projection handoff', () => {
  const { questions, turns } = family();
  expect(
    requestResults(questions, turns, conversationProgress(questions, turns), true),
  ).toBeUndefined();
  const running = questions.map((item) =>
    item.id === 'echo' ? { ...item, status: 'running' as const } : item,
  );
  expect(requestResults(running, turns, conversationProgress(running, turns))).toBeUndefined();
  const pending = questions.map((item) =>
    item.id === 'echo' ? { ...item, status: 'needs_clarification' as const } : item,
  );
  expect(requestResults(pending, turns, conversationProgress(pending, turns))).toBeUndefined();
  const projecting = questions.map((item) =>
    item.id === 'lookup' ? { ...item, status: 'running' as const } : item,
  );
  expect(
    requestResults(projecting, turns, conversationProgress(projecting, turns)),
  ).toBeUndefined();
});

test('withheld lineage and failed rows are never extracted, and unrelated older answers stay outside', () => {
  const { questions, turns } = family();
  const protectedQuestions = [
    q('unrelated', { asked_at: '2026-10-31T00:00:00Z' }),
    ...questions.map((item) =>
      item.id === 'alpha'
        ? { ...item, withheld: 'access.narrowed' }
        : item.id === 'echo'
          ? { ...item, status: 'failed' as const, error: 'failed detail' }
          : item,
    ),
  ];
  const plan = requestResults(
    protectedQuestions,
    turns,
    conversationProgress(protectedQuestions, turns),
  )!;
  expect(plan.questions.map((item) => item.id)).toEqual([
    'delta-result',
    'bravo-eu',
    'bravo-us',
    'charlie',
  ]);
  for (const id of ['alpha-eu', 'alpha-us', 'echo', 'unrelated'])
    expect(plan.resultIds.has(id)).toBe(false);
  expect(plan.conditionIds.has('alpha-eu')).toBe(false);
  const blockedTurns = turns.map((turn) =>
    turn.id === 'lookup' ? { ...turn, withheld: 'source.access' } : turn,
  );
  const blocked = requestResults(
    questions,
    blockedTurns,
    conversationProgress(questions, blockedTurns),
  )!;
  expect(blocked.questions.map((item) => item.id)).toEqual(['charlie', 'echo']);
});

test('unconfirmed rows and their exact notes remain data cards; distinct conditions retain their targets', () => {
  const { questions, turns } = family();
  const changed = questions.map((item) =>
    item.id === 'delta-result'
      ? {
          ...item,
          answer: {
            ...item.answer!,
            fallthrough: [
              {
                engine: 'queryspec' as const,
                kind: 'doubted' as const,
                reason: 'Needs review',
                sql: item.answer!.sql,
              },
            ],
          },
          applied_answer: { term: 'company', meaning: 'our company' },
        }
      : item,
  );
  const plan = requestResults(changed, turns, conversationProgress(changed, turns))!;
  expect(plan.questions[0]).toBe(changed.find((item) => item.id === 'delta-result'));
  expect(plan.questions[0].answer?.fallthrough?.[0].reason).toBe('Needs review');
  expect(plan.conditions).toHaveLength(2);
  expect(
    plan.conditions
      .find((condition) => condition.meaning === 'our company')
      ?.targets.map((item) => item.id),
  ).toEqual(['delta-result']);
});

test('regional results inherit only their own answered branch conditions', () => {
  const { questions, turns } = family();
  const changed = questions.map((item) => {
    if (['alpha-eu', 'alpha-us', 'bravo-eu', 'bravo-us'].includes(item.id))
      return { ...item, applied_answer: undefined };
    if (item.id === 'alpha-split')
      return {
        ...item,
        applied_answer: { term: 'company', meaning: 'Alpha customer scope' },
      };
    if (item.id === 'bravo-split')
      return {
        ...item,
        applied_answer: { term: 'company', meaning: 'Bravo customer scope' },
      };
    if (item.id === 'lookup')
      return {
        ...item,
        answer: null,
        applied_answer: { term: 'discarded', meaning: 'no answer' },
      };
    return item;
  });
  const plan = requestResults(changed, turns, conversationProgress(changed, turns))!;
  expect(
    plan.conditions
      .find((condition) => condition.meaning === 'Alpha customer scope')
      ?.targets.map((item) => item.id),
  ).toEqual(['alpha-eu', 'alpha-us']);
  expect(
    plan.conditions
      .find((condition) => condition.meaning === 'Bravo customer scope')
      ?.targets.map((item) => item.id),
  ).toEqual(['bravo-eu', 'bravo-us']);
  expect(plan.conditions.some((condition) => condition.term === 'discarded')).toBe(false);
  expect(plan.conditionIds.has('lookup')).toBe(false);
});

test('cycles or missing split membership fall back deterministically without using other conversations', () => {
  const one = q('one', { parent_id: 'missing', term_answer: reply('two') });
  const two = q('two', { term_answer: reply('one') });
  const foreign = q('missing', {
    conversation_id: 'elsewhere',
    parts: ['two', 'one'],
  });
  expect(orderRequestResults([two, one], [one, two, foreign]).map((item) => item.id)).toHaveLength(
    2,
  );
  expect(orderRequestResults([one, two], [one, two, foreign]).map((item) => item.id)).toEqual(
    orderRequestResults([two, one], [one, two, foreign]).map((item) => item.id),
  );
});

test('the unified view renders one four-row empty table and keeps original detail actions', async () => {
  const { questions, turns } = family();
  const plan = requestResults(questions, turns, conversationProgress(questions, turns))!;
  const { container } = render(<RequestResults plan={plan} {...shared} />);
  expect(container.querySelectorAll('.applied-conditions')).toHaveLength(1);
  expect(container.querySelectorAll('.empty-results')).toHaveLength(1);
  expect(
    [...container.querySelectorAll('.empty-results-row')].map((row) =>
      row.getAttribute('data-question-id'),
    ),
  ).toEqual(['alpha-eu', 'alpha-us', 'bravo-eu', 'bravo-us']);
  expect(
    [...container.querySelectorAll('.request-result')].map((row) =>
      row.getAttribute('data-result-id'),
    ),
  ).toEqual(['delta-result', 'charlie', 'echo']);
  expect(screen.getByText('delta-result value')).toBeVisible();
  const row = container.querySelector('.empty-results-row')! as HTMLElement;
  await userEvent.click(within(row).getByRole('button'));
  expect(
    within(screen.getByRole('region', { name: 'alpha-eu' })).getByText(
      '선택한 조회 범위에서 일치하는 기록이 없습니다.',
    ),
  ).toBeVisible();
  const details = within(screen.getByRole('region', { name: 'alpha-eu' })).getByRole('button', {
    name: '자세히 보기',
  });
  await userEvent.click(details);
  expect(actions.openDesk).toHaveBeenLastCalledWith('alpha-eu');
});

test('extracted cards and conditions disappear only from their original places; prompts and history remain', () => {
  const { questions, turns } = family();
  const plan = requestResults(questions, turns, conversationProgress(questions, turns))!;
  const exchanges = exchangesOf(questions, turns);
  const { container } = render(
    <>
      {exchanges.map((exchange) => (
        <AgentExchange
          key={exchange.question.id}
          exchange={exchange}
          consolidated={plan}
          {...shared}
        />
      ))}
    </>,
  );
  expect(container.querySelectorAll('.applied-conditions')).toHaveLength(0);
  expect(container.querySelectorAll('.empty-results')).toHaveLength(0);
  expect(container.querySelector('[data-result-id="charlie"]')).toBeNull();
  // Each reply's work settles to its own line; none keeps a progress popup.
  expect(container.querySelectorAll('.current-stage-settled')).toHaveLength(3);
  expect(
    container.querySelectorAll('.conversation-activity-entry[data-kind="process"]'),
  ).toHaveLength(0);
  expect(screen.getByText('request', { selector: '.qa-question' })).toBeVisible();
});

test('a completed group keeps its location and contents when another independent request starts', () => {
  const { questions, turns } = family();
  const before = requestResultGroups(
    questions,
    turns,
    exchangesOf(questions, turns),
    conversationProgress(questions, turns),
  );
  const later = q('another-request', {
    status: 'running',
    answer: null,
    asked_at: '2026-11-01T01:00:00Z',
  });
  const next = [...questions, later];
  const after = requestResultGroups(
    next,
    turns,
    exchangesOf(next, turns),
    conversationProgress(next, turns),
    true,
  );
  expect(before).toHaveLength(1);
  expect(after).toHaveLength(1);
  expect(after[0].id).toBe(before[0].id);
  expect(after[0].afterId).toBe(before[0].afterId);
  expect(after[0].plan.questions).toEqual(before[0].plan.questions);
  const continued = q('resume-old', {
    status: 'running',
    answer: null,
    asked_at: '2026-11-01T02:00:00Z',
    term_answer: reply('scope'),
  });
  const resuming = [...next, continued];
  expect(
    requestResultGroups(
      resuming,
      turns,
      exchangesOf(resuming, turns),
      conversationProgress(resuming, turns),
      true,
    ),
  ).toHaveLength(0);
});

test('memoized results adopt new actions, selected card and inherited conditions', async () => {
  const first = q('first', {
    answer: { ...answer('first'), engine: 'direct' },
  });
  const second = q('second');
  const plan = {
    questions: [first, second],
    resultIds: new Set(['first', 'second']),
    conditionIds: new Set<string>(),
    conditions: [{ term: 'company', meaning: 'Original scope', targets: [first] }],
  };
  const { container, rerender } = render(
    <RequestResults {...shared} plan={plan} pickedId="first" />,
  );
  expect(
    screen.queryByRole('button', { name: '이 답이 맞아요 · 확인한 답으로 남기기' }),
  ).toBeNull();
  const openDesk = vi.fn(),
    verify = vi.fn();
  const nextActions = { ...actions, openDesk, verify };
  rerender(
    <RequestResults
      {...shared}
      plan={{
        ...plan,
        questions: [...plan.questions],
        conditions: [{ ...plan.conditions[0], meaning: 'Updated scope' }],
      }}
      act={nextActions}
      canEdit
      pickedId="second"
    />,
  );
  expect(screen.getByText(/Updated scope/)).toBeInTheDocument();
  expect(screen.queryByText(/Original scope/)).toBeNull();
  expect(container.querySelector('[data-question-id="second"]')).toHaveAttribute('data-picked');
  expect(container.querySelector('[data-question-id="first"]')).not.toHaveAttribute('data-picked');
  const firstCard = container.querySelector('[data-result-id="first"]') as HTMLElement;
  await userEvent.click(within(firstCard).getByRole('button', { name: '자세히 보기' }));
  expect(openDesk).toHaveBeenCalledWith(first.id);
  // Verification lives inside the selected answer's details, not on its card.
  expect(
    screen.queryByRole('button', { name: '이 답이 맞아요 · 확인한 답으로 남기기' }),
  ).toBeNull();
  rerender(<RequestResults {...shared} plan={{ ...plan, questions: [] }} />);
  expect(screen.queryByText('first value')).toBeNull();
  expect(screen.queryByText('second value')).toBeNull();
});

test('memoized results use changed catalog labels and remove a newly withheld result', () => {
  const id = 'table_' + 'a'.repeat(32);
  const item = q('catalog-result', {
    question: 'Requested device records',
    answer: {
      ...answer('catalog-result'),
      spec: {
        records_from: { table: id },
        dimensions: [],
        measures: [],
        period: null,
        reason: '',
      },
    },
  });
  const plan = {
    questions: [item],
    resultIds: new Set([item.id]),
    conditionIds: new Set<string>(),
    conditions: [],
  };
  const snapshot = {
    project_id: 'p',
    tables: [
      {
        id,
        name: 'devices',
        database: 'demo',
        label: 'Original catalog label',
        i18n: {},
        columns: [],
      },
    ],
    metrics: [],
  } as unknown as KnowledgeSnapshot;
  const { rerender } = render(<RequestResults {...shared} plan={plan} snapshot={snapshot} />);
  expect(screen.getByRole('heading', { name: 'Original catalog label' })).toBeVisible();
  const paired = { ...item, id: 'next', question: 'Requested device records after repair' };
  rerender(
    <RequestResults
      {...shared}
      plan={{ ...plan, questions: [item, paired], resultIds: new Set([item.id, paired.id]) }}
      snapshot={snapshot}
    />,
  );
  expect(screen.getByRole('heading', { name: item.question })).toBeVisible();
  expect(screen.getByRole('heading', { name: paired.question })).toBeVisible();
  const updated = {
    ...snapshot,
    tables: [{ ...snapshot.tables[0], label: 'Authorized catalog label' }],
  };
  rerender(
    <RequestResults
      {...shared}
      plan={{ ...plan, questions: [...plan.questions] }}
      snapshot={updated}
    />,
  );
  expect(screen.getByRole('heading', { name: 'Authorized catalog label' })).toBeVisible();
  expect(screen.queryByRole('heading', { name: 'Original catalog label' })).toBeNull();
  const withheld = { ...item, withheld: 'access.narrowed', answer: null };
  rerender(
    <RequestResults {...shared} plan={{ ...plan, questions: [withheld] }} snapshot={updated} />,
  );
  expect(screen.queryByText('catalog-result value')).toBeNull();
  expect(screen.queryByRole('heading', { name: item.question })).toBeNull();
});

test('interleaved empty answers keep their rendered request order and individual detail actions', async () => {
  const questions = [
    q('first-empty', { answer: answer('first-empty', true) }),
    q('middle-result'),
    q('last-empty', { answer: answer('last-empty', true) }),
  ];
  const openDesk = vi.fn();
  const plan = {
    questions,
    resultIds: new Set(questions.map((item) => item.id)),
    conditionIds: new Set<string>(),
    conditions: [],
  };
  const { container } = render(
    <RequestResults {...shared} act={{ ...actions, openDesk }} plan={plan} />,
  );
  const order = [...container.querySelectorAll('.request-result, .empty-results-row')].map(
    (node) => node.getAttribute('data-result-id') ?? node.getAttribute('data-question-id'),
  );
  expect(order).toEqual(['first-empty', 'middle-result', 'last-empty']);
  expect(container.querySelectorAll('.empty-results')).toHaveLength(0);
  for (const id of ['first-empty', 'last-empty']) {
    const card = container.querySelector(`[data-result-id="${id}"]`) as HTMLElement;
    await userEvent.click(within(card).getByRole('button', { name: '자세히 보기' }));
    expect(openDesk).toHaveBeenLastCalledWith(id);
  }
});

test('separate consecutive empty runs remain separate tables around intervening results', async () => {
  const questions = [
    q('a', { answer: answer('a', true) }),
    q('b', { answer: answer('b', true) }),
    q('middle'),
    q('d', { answer: answer('d', true) }),
    q('e', { answer: answer('e', true) }),
  ];
  const openDesk = vi.fn(),
    trace = vi.fn(),
    untrace = vi.fn();
  const plan = {
    questions,
    resultIds: new Set(questions.map((item) => item.id)),
    conditionIds: new Set<string>(),
    conditions: [],
  };
  const { container } = render(
    <RequestResults {...shared} act={{ ...actions, openDesk, trace, untrace }} plan={plan} />,
  );
  const order = [...container.querySelectorAll('.request-result, .empty-results-row')].map(
    (node) => node.getAttribute('data-result-id') ?? node.getAttribute('data-question-id'),
  );
  expect(order).toEqual(['a', 'b', 'middle', 'd', 'e']);
  expect(container.querySelectorAll('.empty-results')).toHaveLength(2);
  for (const id of ['b', 'e']) {
    const row = container.querySelector(
      `.empty-results-row[data-question-id="${id}"]`,
    ) as HTMLElement;
    await userEvent.hover(row);
    expect(trace).toHaveBeenLastCalledWith(questions.find((item) => item.id === id));
    await userEvent.click(within(row).getByRole('button'));
    const detail = screen.getByRole('region', { name: id });
    expect(
      within(detail).getByText('선택한 조회 범위에서 일치하는 기록이 없습니다.'),
    ).toBeVisible();
    await userEvent.click(within(detail).getByRole('button', { name: '자세히 보기' }));
    expect(openDesk).toHaveBeenLastCalledWith(id);
    await userEvent.unhover(row);
    expect(untrace).toHaveBeenCalled();
  }
  expect(screen.getByRole('region', { name: 'b' })).toBeVisible();
  expect(screen.getByRole('region', { name: 'e' })).toBeVisible();
});
