import { act as flush, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, vi } from 'vitest';
import i18n from '../../i18n';
import type { AgentTurn } from '../../lib/agentChat';
import { advanceLive, type LiveTurn, type ResultReadyEvent } from '../../lib/agentProgress';
import type { Question } from '../../lib/questions';
import { AgentExchange } from './AgentExchange';
import type { SlotActions } from './AnswerSlot';
import { AnswerWordingProject, answerTexts } from './AnswerWording';

const nothing = () => {};
const actions: SlotActions = {
  trace: nothing,
  untrace: nothing,
  openDesk: nothing,
  reply: nothing,
  remember: nothing,
  compare: nothing,
  verify: nothing,
  openKnowledge: nothing,
  ask: nothing,
  discuss: nothing,
  resume: nothing,
};
const parent: Question = {
  id: 'turn',
  conversation_id: 'c',
  question: 'Count the demo shops',
  asked_at: '2026-10-23T00:00:00Z',
  finished_at: null,
  status: 'chat',
  response_language: 'en',
  error: '',
  term_answer: null,
  knowledge_added: null,
  remembered: [],
  answer: {
    question: 'Count the demo shops',
    status: 'chat',
    spec: null,
    sql: '',
    columns: [],
    rows: [],
    notes: [],
    message: 'There are twelve demo shops.',
    clarification: null,
    knowledge_version: 5,
    elapsed_ms: {},
    scanned_bytes: 0,
  },
};
const result: Question = {
  ...parent,
  id: 'calculation',
  agent_turn_id: 'turn',
  status: 'answered',
  answer: {
    ...parent.answer!,
    status: 'answered',
    message: '',
    sql: 'SELECT count(*) FROM shops',
    columns: ['Demo shops'],
    rows: [['12']],
  },
};
const turn: AgentTurn = {
  id: 'turn',
  conversation_id: 'c',
  status: 'completed',
  cancel_requested: false,
  created_at: parent.asked_at,
  finished_at: '2026-10-23T00:00:10Z',
  model_id: 'test',
  calls: [],
  question_ids: ['calculation'],
  model_calls: 1,
  input_tokens: 0,
  output_tokens: 0,
  model_usd: 0,
  withheld: '',
};
const view = (
  question = parent,
  agent: AgentTurn | undefined = turn,
  results = [result],
  live?: LiveTurn,
) => (
  <AgentExchange
    exchange={{ question, turn: agent, results }}
    live={live}
    replying={false}
    canEdit={false}
    suggestions={[]}
    snapshot={undefined}
    act={actions}
  />
);
afterEach(async () => {
  vi.unstubAllGlobals();
  await flush(() => i18n.changeLanguage('ko'));
});

test('a settled calculation is placed before its final explanation', async () => {
  const running = { ...parent, status: 'running' as const, answer: null };
  const { container, rerender } = render(
    view(running, { ...turn, status: 'running', draft: 'Reading the demo shops…' }),
  );
  expect(container.querySelector('.agent-results')).toBeNull();
  rerender(view(running, { ...turn, status: 'running', draft: 'There are twelve demo shops.' }));
  expect(container.querySelector('.agent-results')).toBeNull();
  // The final question and turn metadata may arrive in either order.
  rerender(view(parent, { ...turn, status: 'running' }));
  expect(container.querySelector('.agent-results')).toBeNull();
  rerender(view());
  await waitFor(() => expect(container.querySelector('.agent-results')).toBeInTheDocument());
  const response = await screen.findByText(
    (_, node) => node?.tagName === 'P' && node.textContent === 'There are twelve demo shops.',
  );
  expect(
    response.compareDocumentPosition(container.querySelector('.agent-results')!) &
      Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
});

test('completed history is shown in response-then-result order without turn metadata', async () => {
  const { container } = render(
    <AgentExchange
      exchange={{ question: parent, results: [result] }}
      replying={false}
      canEdit={false}
      suggestions={[]}
      snapshot={undefined}
      act={actions}
    />,
  );
  await waitFor(() => expect(container.querySelector('.agent-results')).toBeInTheDocument());
  expect(
    screen
      .getByText(
        (_, node) => node?.tagName === 'P' && node.textContent === 'There are twelve demo shops.',
      )
      .compareDocumentPosition(container.querySelector('.agent-results')!) &
      Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
});

test('results are available before the final explanation finishes translating', async () => {
  await i18n.changeLanguage('en');
  const original = {
    ...parent,
    answer: { ...parent.answer!, message: '예시 매장은 열두 곳입니다.' },
  };
  let finish: (response: Response) => void = () => {};
  vi.stubGlobal(
    'fetch',
    vi.fn(
      () =>
        new Promise<Response>((resolve) => {
          finish = resolve;
        }),
    ),
  );
  const { container } = render(
    <QueryClientProvider client={new QueryClient()}>
      <AnswerWordingProject.Provider value="p">{view(original)}</AnswerWordingProject.Provider>
    </QueryClientProvider>,
  );
  expect(screen.getByRole('status')).toHaveTextContent('Translating');
  expect(container.querySelector('.agent-results')).toBeInTheDocument();
  await flush(async () =>
    finish(
      Response.json({
        language: 'en',
        original: answerTexts(original),
        translated: { message: 'There are twelve demo shops.' },
      }),
    ),
  );
  expect(await screen.findByText('There are twelve demo shops.')).toBeVisible();
  await waitFor(() => expect(container.querySelector('.agent-results')).toBeInTheDocument());
  expect(
    screen
      .getByText(
        (_, node) => node?.tagName === 'P' && node.textContent === 'There are twelve demo shops.',
      )
      .compareDocumentPosition(container.querySelector('.agent-results')!) &
      Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
});

test('a waiting clarification stays accessible so a paused turn can continue', async () => {
  const waiting = { ...parent, status: 'running' as const, answer: null };
  const choice: Question = {
    ...result,
    status: 'needs_clarification',
    answer: {
      ...result.answer!,
      status: 'needs_clarification',
      rows: [],
      columns: [],
      clarification: { kind: 'term', term: 'shops', question: 'Which demo shops?', options: [] },
    },
  };
  const { container } = render(view(waiting, { ...turn, status: 'waiting' }, [choice]));
  await waitFor(() => expect(container.querySelector('.agent-results')).toBeInTheDocument());
  expect(screen.getByText('Which demo shops?')).toBeVisible();
});

const part = (id: string, rows: string, index: number, of = 2): ResultReadyEvent => ({
  type: 'result_ready',
  turn_id: 'turn',
  part_id: id,
  call_id: 'call',
  index,
  of,
  ready_at: '2026-10-23T00:00:04Z',
  elapsed_ms: 4000,
  question: {
    ...result,
    id,
    question: `Part ${id}`,
    answer: { ...result.answer!, columns: [`Shops ${id}`], rows: [[rows]] },
  },
});
const ready = (...parts: ResultReadyEvent[]) =>
  parts.reduce<LiveTurn | undefined>((live, event) => advanceLive(live, event, 0), undefined);

test('early results stay cached until the final reply, then appear below it in arrival order', async () => {
  const running = { ...parent, status: 'running' as const, answer: null };
  const active = { ...turn, status: 'running' as const, finished_at: null };
  const first = part('east', '7', 1);
  const second = part('west', '5', 0);
  const { container, rerender } = render(view(running, active, [], ready(first)));
  expect(container.querySelector('.agent-results')).toBeNull();
  rerender(view(running, active, [], ready(first, second)));
  expect(container.querySelector('.agent-results')).toBeNull();
  const stored = [second.question, first.question, result];
  rerender(view(parent, turn, stored, ready(first, second)));
  await waitFor(() =>
    expect(container.querySelectorAll('.agent-results .answer-slot')).toHaveLength(3),
  );
  const cards = [...container.querySelectorAll('.agent-results .answer-slot')];
  expect(cards.map((slot) => slot.textContent?.match(/Shops [a-z]+|Demo shops/)?.[0])).toEqual([
    'Shops east',
    'Shops west',
    'Demo shops',
  ]);
  const response = await screen.findByText(
    (_, node) => node?.tagName === 'P' && node.textContent === 'There are twelve demo shops.',
  );
  expect(
    response.compareDocumentPosition(container.querySelector('.agent-results')!) &
      Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
  expect(
    container
      .querySelector('.agent-results')!
      .compareDocumentPosition(container.querySelector('details.agent-turn-history')!) &
      Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
});

test('a turn whose access narrowed shows nothing early', () => {
  const running = { ...parent, status: 'running' as const, answer: null };
  const narrowed = { ...turn, status: 'running' as const, withheld: 'access.narrowed' };
  const { container } = render(view(running, narrowed, [], ready(part('east', '7', 0, 1))));
  expect(container.querySelector('.agent-results')).toBeNull();
});

const pendingSibling: Question = {
  ...result,
  id: 'still-running',
  question: 'Count the remaining demo shops',
  status: 'running',
  stage: 'queryspec',
  step: 'query',
  answer: null,
};
const choiceSibling: Question = {
  ...result,
  id: 'needs-choice',
  status: 'needs_clarification',
  answer: {
    ...result.answer!,
    status: 'needs_clarification',
    rows: [],
    columns: [],
    sql: '',
    clarification: {
      kind: 'choice',
      term: 'region',
      question: 'Which demo region?',
      options: [{ label: 'East', description: '', meaning: '', refers: [] }],
    },
  },
};

test('an actionable child appears before parent completion with siblings, but waits for slot release', async () => {
  const runningParent = { ...parent, status: 'running' as const, answer: null };
  const children = [result, choiceSibling, pendingSibling];
  const { container, rerender } = render(
    view(runningParent, { ...turn, status: 'running' }, children),
  );
  await waitFor(() =>
    expect(container.querySelectorAll('.agent-results .answer-slot')).toHaveLength(3),
  );
  expect(screen.getByText('Which demo region?')).toBeVisible();
  expect(screen.getByRole('radio', { name: /East/ })).toBeDisabled();
  expect(screen.getByText(pendingSibling.question)).toBeVisible();
  const readyCard = container.querySelector('[data-result-id="calculation"] .answer-slot');
  const workingCard = container.querySelector('[data-result-id="still-running"] .answer-slot');
  expect(workingCard?.querySelector('.question-progress')).not.toBeNull();
  // The private turn may be final before its public parent projection catches up.
  rerender(view(runningParent, turn, children));
  expect(screen.getByRole('radio', { name: /East/ })).toBeEnabled();
  expect(container.querySelector('.agent-turn[data-active]')).toBeNull();
  expect(container.querySelector('[data-result-id="calculation"] .answer-slot')).toBe(readyCard);
  expect(container.querySelector('[data-result-id="still-running"] .answer-slot')).toBe(
    workingCard,
  );
  rerender(
    view(parent, turn, [
      result,
      choiceSibling,
      {
        ...pendingSibling,
        status: 'answered',
        answer: { ...result.answer!, columns: ['Remaining shops'], rows: [['5']] },
      },
    ]),
  );
  expect(container.querySelector('[data-result-id="calculation"] .answer-slot')).toBe(readyCard);
  expect(container.querySelector('[data-result-id="still-running"] .question-progress')).toBeNull();
  expect(screen.getByText('Remaining shops')).toBeVisible();
});

test('fresh running and clarified child states replace stale ready-event copies', async () => {
  const stale = part(pendingSibling.id, '999', 0);
  const { container, rerender } = render(
    view(parent, turn, [pendingSibling, choiceSibling], ready(stale)),
  );
  expect(container.querySelectorAll('.agent-results .answer-slot')).toHaveLength(2);
  expect(
    container.querySelector('[data-result-id="still-running"] .question-progress'),
  ).not.toBeNull();
  expect(container.textContent).not.toContain('999');
  rerender(
    view(parent, turn, [pendingSibling, { ...choiceSibling, status: 'clarified' }], ready(stale)),
  );
  expect(screen.getByRole('radio', { name: /East/ })).toBeDisabled();
  expect(
    container.querySelector('[data-result-id="still-running"] .question-progress'),
  ).not.toBeNull();
});

test.each(['question', 'turn'])(
  'a fresh %s access refusal hides stored and cached child results',
  (refused) => {
    const { container } = render(
      view(
        refused === 'question' ? { ...parent, withheld: 'access.narrowed' } : parent,
        refused === 'turn' ? { ...turn, withheld: 'access.narrowed' } : turn,
        [result, pendingSibling, choiceSibling],
        ready(part('stale', '999', 0)),
      ),
    );
    expect(container.querySelector('.agent-results')).toBeNull();
    expect(container.textContent).not.toContain('999');
    expect(container.textContent).not.toContain(pendingSibling.question);
  },
);

test.each(['failed', 'cancelled'] as const)(
  'a merely %s parent keeps independently readable results',
  (status) => {
    const { container } = render(view({ ...parent, status }, { ...turn, status }, [result]));
    expect(container.querySelector('.agent-results')).not.toBeNull();
    expect(screen.getByText('Demo shops')).toBeVisible();
  },
);

test('multiple pending children share one form while finished and running siblings retain their cards', async () => {
  const choice = (id: string): Question => ({
    ...result,
    id,
    status: 'needs_clarification',
    question: `${id} purchase scope`,
    answer: {
      ...result.answer!,
      status: 'needs_clarification',
      clarification: {
        kind: 'choice',
        term: 'purchase',
        question: `Which ${id}?`,
        options: [{ label: 'Supplies', description: '', meaning: '', refers: [] }],
      },
    },
  });
  const south = choice('south');
  const north = choice('north');
  const running: Question = {
    ...result,
    id: 'west',
    question: 'West purchase count',
    status: 'running',
    answer: null,
  };
  const batchActions = { ...actions, replyBatch: vi.fn() };
  const draw = (children: Question[], hidden = false) => (
    <AgentExchange
      exchange={{
        question: { ...parent, withheld: hidden ? 'access.narrowed' : undefined },
        turn,
        results: children,
      }}
      replying={false}
      canEdit={false}
      suggestions={[]}
      snapshot={undefined}
      act={batchActions}
    />
  );
  const { container, rerender } = render(draw([result, south, north, running]));
  expect(screen.getAllByRole('region', { name: '확인할 사항' })).toHaveLength(1);
  expect(container.querySelectorAll('.clarify')).toHaveLength(0);
  expect(container.querySelector('[data-result-id="calculation"]')).toBeInTheDocument();
  expect(container.querySelector('[data-result-id="west"] .question-progress')).toBeInTheDocument();
  rerender(draw([result, { ...south, status: 'clarified' }, north, running]));
  expect(screen.getAllByRole('region', { name: '확인할 사항' })).toHaveLength(1);
  expect(container.querySelectorAll('.clarify')).toHaveLength(0);
  rerender(draw([result, south, north, running], true));
  expect(screen.queryByRole('region', { name: '확인할 사항' })).toBeNull();
  expect(container.querySelectorAll('.agent-result')).toHaveLength(0);
});

test('a sequential batch shows completed children while its remaining reply still runs', () => {
  const active: AgentTurn = {
    ...turn,
    status: 'running',
    calls: [
      { id: 'reply-1', name: 'reply', status: 'completed', elapsed_ms: 10 },
      { id: 'reply-2', name: 'reply', status: 'running', elapsed_ms: 0 },
    ],
  };
  const { container, rerender } = render(
    view({ ...parent, status: 'running', answer: null }, active, [result]),
  );
  expect(container.querySelector('[data-result-id="calculation"]')).toBeInTheDocument();
  rerender(
    view({ ...parent, status: 'running', answer: null, withheld: 'access.narrowed' }, active, [
      result,
    ]),
  );
  expect(container.querySelector('[data-result-id="calculation"]')).toBeNull();
});

test('unrecognized scope metadata keeps both single cards when only one child can join a group', () => {
  const pending: Question = {
    ...result,
    status: 'needs_clarification',
    answer: {
      ...result.answer!,
      status: 'needs_clarification',
      clarification: {
        kind: 'choice',
        term: 'scope',
        question: 'Which purchase scope?',
        options: [],
      },
    },
  };
  const invalid: Question = {
    ...pending,
    id: 'unknown-scope',
    answer: {
      ...pending.answer!,
      scope_selection: { id: '', parts: [], max_selected: 0 },
    },
  };
  const { container } = render(
    <AgentExchange
      exchange={{ question: parent, turn, results: [pending, invalid] }}
      replying={false}
      canEdit={false}
      suggestions={[]}
      snapshot={undefined}
      act={{ ...actions, replyBatch: vi.fn() }}
    />,
  );
  expect(container.querySelectorAll('.clarify')).toHaveLength(2);
  expect(container.querySelector('.clarification-group')).toBeNull();
});
