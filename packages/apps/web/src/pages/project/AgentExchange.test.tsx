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
