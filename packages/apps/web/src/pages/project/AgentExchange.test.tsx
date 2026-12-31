import { act as flush, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ComponentProps } from 'react';
import { afterEach, describe, vi } from 'vitest';
import i18n from '../../i18n';
import type { AgentTurn } from '../../lib/agentChat';
import {
  advanceLive,
  type LiveTurn,
  type ResultReadyEvent,
  type CalculationReadyEvent,
} from '../../lib/agentProgress';
import type { Question } from '../../lib/questions';
import { AgentExchange } from './AgentExchange';
import { orderRequestResults } from './request-results';
import type { SlotActions } from './AnswerSlot';
import { AnswerWordingProject, answerTexts } from './AnswerWording';

const nothing = () => {};
/** The checked calculations folded beneath the stage, opened. */
const openCheckedCalculations = async (container: HTMLElement) => {
  const fold = container.querySelector<HTMLDetailsElement>('details.agent-checked-calculations')!;
  await userEvent.click(fold.querySelector('summary')!);
  return fold;
};
/** The settled progress line, when it opens the answer's details. */
const progressLine = (container: HTMLElement) =>
  container.querySelector<HTMLButtonElement>('button.current-stage-settled');
const actions: SlotActions = {
  trace: nothing,
  untrace: nothing,
  openDesk: nothing,
  reply: nothing,
  remember: nothing,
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
  act: SlotActions = actions,
) => (
  <AgentExchange
    exchange={{ question, turn: agent, results }}
    live={live}
    replying={false}
    canEdit={false}
    suggestions={[]}
    snapshot={undefined}
    act={act}
  />
);
afterEach(async () => {
  vi.unstubAllGlobals();
  await flush(() => i18n.changeLanguage('ko'));
});

test('a completed direct reply localizes its child notice without a wording request', async () => {
  const note = {
    code: 'period.no_data',
    params: { start: '2026-10-01', end: '2026-10-31', newest: '2014-05-30' },
    text: '요청 기간(2026-10-01~2026-10-31)에는 데이터가 없습니다. 최신 데이터는 2014-05-30까지입니다.',
  };
  const original = { ...parent, answer: { ...parent.answer!, message: note.text } };
  const child: Question = {
    ...result,
    status: 'not_answerable',
    error: note.text,
    answer: {
      ...result.answer!,
      status: 'not_answerable',
      message: note.text,
      rows: [],
      notes: [note],
    },
  };
  const fetch = vi.fn();
  vi.stubGlobal('fetch', fetch);
  const { container } = render(
    <QueryClientProvider client={new QueryClient()}>
      <AnswerWordingProject.Provider value="p">
        {view(
          original,
          { ...turn, calls: [{ id: 'reply', name: 'reply', status: 'done', elapsed_ms: 1 }] },
          [child],
        )}
      </AnswerWordingProject.Provider>
    </QueryClientProvider>,
  );
  for (const [language, expected] of [
    ['en', 'There is no data for 2026-10-01–2026-10-31. The newest data is from 2014-05-30.'],
    [
      'ja',
      '指定期間（2026-10-01〜2026-10-31）のデータはありません。最新データは2014-05-30までです。',
    ],
  ]) {
    await flush(() => i18n.changeLanguage(language));
    await waitFor(() =>
      expect(container.querySelector('.agent-prose')).toHaveTextContent(expected),
    );
    expect(container.querySelector('.agent-results .answer-availability')).toHaveTextContent(
      expected,
    );
    expect(container).not.toHaveTextContent(note.text);
  }
  expect(fetch).not.toHaveBeenCalled();
  expect(original.answer.message).toBe(note.text);
  expect(original.response_language).toBe('en');
});

test('a completed direct reply localizes its child refusal without rewriting records', async () => {
  const text = 'dw.orders에 없는 컬럼 주문번호';
  const original = { ...parent, answer: { ...parent.answer!, message: text } };
  const child: Question = {
    ...result,
    status: 'not_answerable',
    error: text,
    answer: {
      ...result.answer!,
      status: 'not_answerable',
      message: text,
      rows: [],
      refusal: { code: 'column.unknown', params: { table: 'dw.orders', column: '주문번호' } },
    },
  };
  const fetch = vi.fn();
  vi.stubGlobal('fetch', fetch);
  const { container } = render(
    <QueryClientProvider client={new QueryClient()}>
      <AnswerWordingProject.Provider value="p">
        {view(original, turn, [child])}
      </AnswerWordingProject.Provider>
    </QueryClientProvider>,
  );
  for (const [language, expected] of [
    ['en', 'Column 주문번호 does not exist in dw.orders.'],
    ['ja', 'dw.ordersに列주문번호はありません。'],
  ]) {
    await flush(() => i18n.changeLanguage(language));
    await waitFor(() =>
      expect(container.querySelector('.agent-prose')).toHaveTextContent(expected),
    );
    expect(container.querySelector('.agent-results .answer-problem')).toHaveTextContent(expected);
    expect(container).not.toHaveTextContent(text);
  }
  expect(fetch).not.toHaveBeenCalled();
  expect(original.answer.message).toBe(text);
  expect(original.response_language).toBe('en');
});

test.each(['text-note', 'partial-match'])(
  'a completed reply preserves arbitrary source prose (%s)',
  async (kind) => {
    const text = '원문에서 인용한 사용자 문장입니다.';
    const message = kind === 'text-note' ? text : `${text} Further explanation.`;
    const note = {
      code: kind === 'text-note' ? 'text' : 'period.no_data',
      params: { text, start: '2026-10-01', end: '2026-10-31', newest: '2014-05-30' },
      text,
    };
    const original = { ...parent, answer: { ...parent.answer!, message } };
    const child = { ...result, answer: { ...result.answer!, notes: [note] } };
    const { container } = render(view(original, turn, [child]));
    for (const language of ['en', 'ja']) {
      await flush(() => i18n.changeLanguage(language));
      await waitFor(() =>
        expect(container.querySelector('.agent-prose')).toHaveTextContent(message),
      );
    }
  },
);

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
      Node.DOCUMENT_POSITION_PRECEDING,
  ).toBeTruthy();
});

const shopTable = '| Shop | Orders |\n|---|---|\n| North | 1,250 |\n| South | 980 |';
const byShop: Question = {
  ...result,
  id: 'by-shop',
  answer: {
    ...result.answer!,
    spec: {
      dimensions: [{ table: 'demo.shops', column: 'name', label: 'Shop', time_grain: null }],
      measures: [{ metric: null, label: 'Orders', divide_by: null }],
      period: null,
      reason: '',
    },
    columns: ['Shop', 'Orders'],
    column_types: ['varchar', 'bigint'],
    rows: [
      ['North', '1250'],
      ['South', '980'],
    ],
  },
};
const saying = (message: string) => ({
  ...parent,
  finished_at: turn.finished_at,
  answer: { ...parent.answer!, message },
});

test('a table the finished reply writes again is folded under its result, and still copied', async () => {
  await i18n.changeLanguage('en');
  const said = saying(`North sells the most.\n\n${shopTable}`);
  const settled = { ...turn, question_ids: ['by-shop'] };
  const { container, rerender } = render(
    view(said, { ...settled, status: 'running', finished_at: null }, [byShop]),
  );
  const fold = () => container.querySelector<HTMLDetailsElement>('details.repeated-table');
  await screen.findByText('North sells the most.');
  expect(fold()).toBeNull();
  rerender(view(said, settled, [byShop]));
  await waitFor(() => expect(fold()).not.toBeNull());
  expect(fold()).not.toHaveAttribute('open');
  expect(within(fold()!).getByText('Same table as the result above')).toBeVisible();
  expect(container.querySelectorAll('.agent-results table')).toHaveLength(1);
  const user = userEvent.setup();
  const writeText = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue();
  vi.spyOn(navigator.clipboard, 'write').mockRejectedValue(new Error('no'));
  await user.click(await screen.findByRole('button', { name: 'Copy answer' }));
  await waitFor(() => expect(writeText).toHaveBeenCalled());
  expect(writeText.mock.calls[0][0]).toContain('North sells the most.');
  expect(writeText.mock.calls[0][0]).toMatch(/North\s+1,250\s+South\s+980/);
  vi.restoreAllMocks();
});

test.each<[string, string, Question]>([
  ['one digit differs', shopTable.replace('980', '981'), byShop],
  ['the result is withheld', shopTable, { ...byShop, withheld: 'data', answer: null } as Question],
])('a table of the reply stays as it was written where %s', async (_name, table, given) => {
  const { container } = render(
    view(saying(`North.\n\n${table}`), { ...turn, question_ids: ['by-shop'] }, [given]),
  );
  await waitFor(() => expect(container.querySelector('.agent-answer-tail table')).not.toBeNull());
  expect(container.querySelector('details.repeated-table')).toBeNull();
});

test('completed history is shown in result-then-response order without turn metadata', async () => {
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
      Node.DOCUMENT_POSITION_PRECEDING,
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
  expect(
    within(container.querySelector<HTMLElement>('.agent-answer-tail')!).getByRole('status'),
  ).toHaveTextContent('Translating');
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
      Node.DOCUMENT_POSITION_PRECEDING,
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

const calculation = (): CalculationReadyEvent => ({
  type: 'calculation_ready',
  turn_id: turn.id,
  part_id: result.id,
  call_id: 'calculation',
  preview_id: 'preview-one',
  ready_at: new Date().toISOString(),
  elapsed_ms: 1000,
  question: {
    ...result,
    revision: 2,
    status: 'running',
    answer: null,
    calculation_preview: {
      id: 'preview-one',
      revision: 2,
      created_at: new Date().toISOString(),
      observed_at: new Date().toISOString(),
      expires_at: new Date(Date.now() + 60_000).toISOString(),
      answer: result.answer!,
    },
  },
});

test('a checked calculation is folded beneath the stage without becoming a temporary answer card', async () => {
  const event = calculation();
  const active = {
    ...turn,
    status: 'running' as const,
    calculation_previews: [
      {
        part_id: result.id,
        call_id: event.call_id,
        preview_id: event.preview_id,
        ready_at: event.ready_at,
      },
    ],
  };
  const { container } = render(
    <AgentExchange
      exchange={{
        question: { ...parent, status: 'running', answer: null },
        turn: active,
        results: [],
      }}
      live={advanceLive(undefined, event, 0)}
      holdResults
      ownsRequestProgress
      replying={false}
      canEdit={false}
      suggestions={[]}
      snapshot={undefined}
      act={actions}
    />,
  );
  expect(container.querySelector('details.agent-checked-calculations')).not.toHaveAttribute('open');
  expect(container.querySelector('.agent-results .calculation-preview')).toBeNull();
  const history = await openCheckedCalculations(container);
  expect(history).toHaveAttribute('open');
  expect(history.querySelector('.calculation-preview')).toHaveTextContent('12');
  expect(history).toHaveTextContent('문서 근거를 확인하고 있습니다.');
  expect(history.querySelector('.calculation-preview .answer-open-desk')).toBeNull();
  expect(history.querySelector('.calculation-preview .save-reference')).toBeNull();
  expect(container.querySelector('[data-certified-result]')).toBeNull();
});

test('a checked calculation its reader opened stays open while other parts go on', async () => {
  const event = calculation();
  const reference = {
    part_id: result.id,
    call_id: event.call_id,
    preview_id: event.preview_id,
    ready_at: event.ready_at,
  };
  const active = { ...turn, status: 'running' as const, calculation_previews: [reference] };
  const running = { ...parent, status: 'running' as const, answer: null };
  const live = advanceLive(undefined, event, 0);
  const other = { ...event.question, id: 'other-part', calculation_preview: null };
  const draw = (revision: number, more: Question[] = []) =>
    view(running, active, [event.question, { ...other, revision }, ...more], live);
  const { container, rerender } = render(draw(1));
  const fold = await openCheckedCalculations(container);
  // Its own node, never one drawn in its place: what was opened, and where it was scrolled.
  for (const next of [draw(2), draw(3), draw(3, [{ ...other, id: 'one-more', revision: 1 }])]) {
    await flush(async () => rerender(next));
    expect(container.querySelector('details.agent-checked-calculations')).toBe(fold);
    expect(fold).toHaveAttribute('open');
  }
});

test('a checked calculation is gone on the second it is no longer good for', async () => {
  const event = calculation();
  const reference = {
    part_id: result.id,
    call_id: event.call_id,
    preview_id: event.preview_id,
    ready_at: event.ready_at,
  };
  const active = { ...turn, status: 'running' as const, calculation_previews: [reference] };
  const running = { ...parent, status: 'running' as const, answer: null };
  vi.useFakeTimers({ toFake: ['performance', 'setInterval', 'clearInterval'] });
  try {
    const { container } = render(view(running, active, [], advanceLive(undefined, event, 0)));
    const shown = () => container.querySelector('[data-calculation-preview]');
    flush(() => void vi.advanceTimersByTime(58_000));
    expect(shown()).not.toBeNull();
    flush(() => void vi.advanceTimersByTime(2_000));
    expect(shown()).toBeNull();
  } finally {
    vi.useRealTimers();
  }
});

test('preview revocation, reclaim, expiry and final replacement override a replayed event', async () => {
  const event = calculation();
  const reference = {
    part_id: result.id,
    call_id: event.call_id,
    preview_id: event.preview_id,
    ready_at: event.ready_at,
  };
  const active = { ...turn, status: 'running' as const, calculation_previews: [reference] };
  const running = { ...parent, status: 'running' as const, answer: null };
  const live = advanceLive(undefined, event, 0);
  const { container, rerender } = render(view(running, active, [], live));
  await openCheckedCalculations(container);
  const history = container;
  expect(history.querySelector('[data-calculation-preview]')).not.toBeNull();
  for (const current of [
    { ...event.question, revision: 3, calculation_preview: null },
    { ...event.question, revision: 3, withheld: 'access.narrowed' },
    { ...event.question, revision: 3, cancel_requested: true },
    { ...event.question, revision: 3, status: 'failed' as const },
    { ...result, revision: 3 },
    {
      ...event.question,
      revision: 3,
      calculation_preview: { ...event.question.calculation_preview!, id: 'reclaimed-run' },
    },
    {
      ...event.question,
      revision: 3,
      calculation_preview: {
        ...event.question.calculation_preview!,
        expires_at: new Date(Date.now() - 1).toISOString(),
      },
    },
  ]) {
    rerender(view(running, active, [current], live));
    expect(history.querySelector('[data-calculation-preview]')).toBeNull();
  }
  rerender(view(running, { ...active, calculation_previews: [] }, [], live));
  expect(history.querySelector('[data-calculation-preview]')).toBeNull();
  rerender(view(running, { ...active, cancel_requested: true }, [], live));
  expect(history.querySelector('[data-calculation-preview]')).toBeNull();
  expect(history.querySelector('details.agent-checked-calculations')).toBeNull();
  const completed = { ...parent, status: 'chat' as const };
  const final = advanceLive(
    live,
    {
      type: 'result_ready',
      turn_id: turn.id,
      part_id: result.id,
      call_id: event.call_id,
      index: 0,
      of: 1,
      ready_at: event.ready_at,
      elapsed_ms: 2000,
      question: { ...result, revision: 3 },
    },
    0,
  );
  rerender(view(running, active, [event.question], final));
  expect(container.querySelector('[data-calculation-preview]')).toBeNull();
  expect(container.querySelectorAll('[data-certified-result]')).toHaveLength(1);
  rerender(view(completed, turn, [{ ...result, revision: 3 }], final));
  expect(container.querySelector('[data-calculation-preview]')).toBeNull();
  expect(container.querySelectorAll('.answer-figure strong')).toHaveLength(1);
});

test('certified results appear before the final reply, in the order they were asked, and stay as they came', async () => {
  const running = { ...parent, status: 'running' as const, answer: null };
  const active = { ...turn, status: 'running' as const, finished_at: null };
  const first = part('east', '7', 1);
  const second = part('west', '5', 0);
  const { container, rerender } = render(view(running, active, [], ready(first)));
  const workspace = screen.getByRole('region', { name: '답변 진행' });
  const east = container.querySelector('[data-result-id="east"]');
  expect(screen.getByText('Shops east')).toBeVisible();
  expect(container.querySelectorAll('[data-certified-result]')).toHaveLength(1);
  rerender(view(running, active, [], ready(first, second)));
  expect(screen.getByText('Shops west')).toBeVisible();
  expect(container.querySelectorAll('[data-certified-result]')).toHaveLength(2);
  const stored = [second.question, first.question, result];
  rerender(view(parent, turn, stored, ready(first, second)));
  await waitFor(() =>
    expect(container.querySelectorAll('.agent-results .answer-slot')).toHaveLength(3),
  );
  const cards = [...container.querySelectorAll('.agent-results .answer-slot')];
  expect(cards.map((slot) => slot.textContent?.match(/Shops [a-z]+|Demo shops/)?.[0])).toEqual([
    'Shops west',
    'Shops east',
    'Demo shops',
  ]);
  expect(container.querySelector('[data-result-id="east"]')).toBe(east);
  const response = await screen.findByText(
    (_, node) => node?.tagName === 'P' && node.textContent === 'There are twelve demo shops.',
  );
  expect(
    response.compareDocumentPosition(container.querySelector('.agent-results')!) &
      Node.DOCUMENT_POSITION_PRECEDING,
  ).toBeTruthy();
  // The work comes under the results and the reply, in the order it happened.
  expect(
    container
      .querySelector('.agent-results')!
      .compareDocumentPosition(container.querySelector('.current-stage')!) &
      Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
  expect(
    response.compareDocumentPosition(container.querySelector('.current-stage')!) &
      Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
  expect(screen.getByRole('region', { name: '답변 진행' })).toBe(workspace);
});

describe('the places of several results, from when their question is taken apart', () => {
  const SHARED = 'For the whole year, among the demo shops that opened twice or more, ';
  const PARTS = ['count the shops', 'count the visits by region', 'list the five busiest shops'];
  const IDS = ['shops', 'visits', 'busiest'];
  const running = { ...parent, status: 'running' as const, answer: null };
  const active = { ...turn, status: 'running' as const, finished_at: null, question_ids: IDS };
  const child = (at: number, change: Partial<Question> = {}): Question => ({
    ...result,
    id: IDS[at],
    question: `${SHARED}${PARTS[at]}. Leave out the closed ones.`,
    status: 'running',
    answer: null,
    revision: 1,
    ...change,
  });
  const told = (at: number, value: string) => {
    const event = part(IDS[at], value, at, 3);
    event.question = child(at, { ...event.question, question: child(at).question, revision: 2 });
    return event;
  };
  const headings = () =>
    screen.getAllByRole('heading', { level: 3 }).map(({ textContent }) => textContent);
  const states = (container: HTMLElement) =>
    [...container.querySelectorAll('.report-result-state')].map(({ textContent }) => textContent);

  test('each result comes in where its place was, in whatever order they come', () => {
    const waiting = IDS.map((_, at) => child(at));
    const { container, rerender } = render(view(running, active, waiting));
    const report = screen.getByRole('region', { name: '분석 결과' });
    expect(headings()).toEqual([
      '01Count the shops',
      '02Count the visits by region',
      '03List the five busiest shops',
    ]);
    expect(states(container)).toEqual(['계산 중', '계산 중', '계산 중']);
    expect(within(report).getByRole('status')).toHaveTextContent('3개 계산 중');
    // Its whole question is a press away, as under the title of a result.
    expect(within(report).getAllByRole('button')).toHaveLength(3);
    const places = [...container.querySelectorAll('[data-place]')];
    expect(places).toHaveLength(3);
    expect(container.querySelector('[data-result-id]')).toBeNull();

    const [first, second, third] = [told(0, '12'), told(1, '7'), told(2, '9')];
    const tried = child(0, { tried: ['queryspec'], stage: 'direct' });
    rerender(view(running, active, [tried, waiting[1], waiting[2]], ready(second)));
    expect(states(container)).toEqual(['다른 방법으로 계산 중', '완료', '계산 중']);
    expect(within(report).getByRole('status')).toHaveTextContent('3개 중 1개 완료');
    expect(container.querySelector('[data-result-id="visits"]')).toBe(places[1]);
    expect(within(places[1] as HTMLElement).getByText('Shops visits')).toBeVisible();

    rerender(view(running, active, [tried, waiting[1], waiting[2]], ready(second, third, first)));
    expect([...container.querySelectorAll('[data-result-id]')]).toEqual(places);
    // What says how far each is goes once nothing is left to wait for.
    expect(states(container)).toEqual([]);
    expect(within(report).getByRole('status')).not.toHaveTextContent('완료');
  });

  test('words that come after the places go under them', async () => {
    await i18n.changeLanguage('en');
    const say = (sequence: number, text: string) => ({
      sequence,
      source: 'agent' as const,
      kind: 'preface',
      text,
    });
    const before = { ...active, narration: [say(1, 'I will count three things.')] };
    const waiting = IDS.map((_, at) => child(at));
    const { container, rerender } = render(view(running, before, waiting));
    const words = (text: string) => (_: string, node: Element | null) =>
      node?.tagName === 'P' && node.textContent === text;
    const intro = await screen.findByText(words('I will count three things.'));
    const place = container.querySelector('[data-place]')!;
    expect(intro.compareDocumentPosition(place) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    const after = { ...before, narration: [...before.narration, say(2, 'The visits are long.')] };
    rerender(view(running, after, waiting));
    const later = await screen.findByText(words('The visits are long.'));
    expect(place.compareDocumentPosition(later) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  test.each<[string, Partial<Question>, Partial<AgentTurn>]>([
    ['stopped', { cancel_requested: true }, { cancel_requested: true, status: 'cancelled' }],
    ['not the reader’s any more', { withheld: 'access.narrowed' }, {}],
    ['withdrawn with its turn', {}, { withheld: 'access.narrowed' }],
  ])('nothing of them is left once the answer is %s', (_, asked, own) => {
    const waiting = IDS.map((_, at) => child(at));
    const { container, rerender } = render(view(running, active, waiting));
    expect(container.querySelectorAll('[data-place]')).toHaveLength(3);
    rerender(view({ ...running, ...asked }, { ...active, ...own }, waiting));
    expect(container.querySelector('[data-place]')).toBeNull();
    expect(container).not.toHaveTextContent('Count the visits by region');
  });

  test('one calculation has no place: it is the answer', () => {
    const { container } = render(view(running, { ...active, question_ids: ['shops'] }, [child(0)]));
    expect(container.querySelector('[data-place]')).toBeNull();
    expect(screen.queryByRole('region', { name: '분석 결과' })).toBeNull();
  });
});

test('a visible result keeps earlier narration above and new narration and prose below', async () => {
  await i18n.changeLanguage('en');
  const running = { ...parent, status: 'running' as const, answer: null };
  const first = {
    sequence: 1,
    source: 'agent' as const,
    kind: 'preface',
    text: 'I will count the demo shops.',
  };
  const next = { ...first, sequence: 2, text: 'The count is ready; I will check its context.' };
  const active = { ...turn, status: 'running' as const, narration: [first] };
  const { container, rerender } = render(view(running, active, []));
  const paragraph = (text: string) => (_: string, node: Element | null) =>
    node?.tagName === 'P' && node.textContent === text;
  const introduction = await screen.findByText(paragraph(first.text));
  const event = part('east', '7', 0, 1);
  rerender(view(running, active, [], ready(event)));
  const card = container.querySelector('[data-result-id="east"]')!;
  expect(card).toBeInTheDocument();
  const later = {
    ...active,
    model_calls: 2,
    narration: [first, next],
    draft: 'Seven demo shops match this calculation.',
  };
  rerender(view(running, later, [], ready(event)));
  expect(container.querySelector('[data-result-id="east"]')).toBe(card);
  expect(screen.getByText(paragraph(first.text))).toBe(introduction);
  expect(
    introduction.compareDocumentPosition(card) & Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
  expect(container).not.toHaveTextContent(later.draft);
  for (const words of [next.text]) {
    const prose = await screen.findByText(paragraph(words));
    expect(prose.compareDocumentPosition(card) & Node.DOCUMENT_POSITION_PRECEDING).toBeTruthy();
  }
  const completed = { ...later, status: 'completed' as const, draft: '' };
  rerender(view(parent, completed, [event.question], ready(event)));
  // The later sentence leaves the reply once it settles; the answer's details keep it.
  await waitFor(() =>
    expect(container.querySelector('.agent-answer-tail')).not.toHaveTextContent(next.text),
  );
  expect(container.querySelector('[data-result-id="east"]')).toBe(card);
  expect(completed.narration).toEqual([first, next]);
  rerender(view(running, { ...later, withheld: 'access.narrowed' }, [], ready(event)));
  expect(container.querySelector('.agent-prose')).toBeNull();
  expect(container.querySelector('[data-result-id]')).toBeNull();
});

test('a result preceding accepted narration stays visible while its draft is withheld', async () => {
  await i18n.changeLanguage('en');
  const running = { ...parent, status: 'running' as const, answer: null };
  const active = { ...turn, status: 'running' as const, draft: 'I am checking' };
  const { container, rerender } = render(view(running, active, []));
  expect(container.querySelector('.agent-prose')).toBeNull();
  const event = part('east', '7', 0, 1);
  rerender(view(running, active, [], ready(event)));
  const card = container.querySelector('[data-result-id="east"]')!;
  for (const draft of [active.draft, 'I am checking the seven matching shops.']) {
    rerender(view(running, { ...active, draft }, [], ready(event)));
    const prose = container.querySelectorAll('.agent-prose');
    expect(prose).toHaveLength(0);
    expect(container.querySelector('[data-result-id="east"]')).toBe(card);
  }
});

test('a reply after consolidated cards is cleared from its host when access narrows', async () => {
  const host = document.createElement('div');
  document.body.append(host);
  const hosted = (agent: AgentTurn) => (
    <AgentExchange
      exchange={{ question: parent, turn: agent, results: [result] }}
      responseHost={host}
      replying={false}
      canEdit={false}
      suggestions={[]}
      snapshot={undefined}
      act={actions}
    />
  );
  try {
    const { rerender } = render(hosted(turn));
    await waitFor(() => expect(host).toHaveTextContent('There are twelve demo shops.'));
    rerender(hosted({ ...turn, withheld: 'access.narrowed' }));
    expect(host.textContent).toBe('');
  } finally {
    host.remove();
  }
});

test.each([false, true])(
  'a restored completed data reply archives its prefaces after the request barrier (%s)',
  async (initiallyHeld) => {
    await i18n.changeLanguage('en');
    const first = {
      sequence: 1,
      source: 'agent' as const,
      kind: 'preface',
      text: 'I will count the demo shops.',
    };
    const later = { ...first, sequence: 2, text: 'I am checking the result.' };
    const restored = { ...turn, narration: [first, later] };
    const draw = (holdResults: boolean) => (
      <AgentExchange
        exchange={{ question: parent, turn: restored, results: [result] }}
        holdResults={holdResults}
        replying={false}
        canEdit={false}
        suggestions={[]}
        snapshot={undefined}
        act={actions}
      />
    );
    const { container, rerender } = render(draw(initiallyHeld));
    if (initiallyHeld) {
      await waitFor(() =>
        expect(container.querySelector('.agent-prose')).toHaveTextContent(later.text),
      );
      rerender(draw(false));
    }
    await waitFor(() =>
      expect(container.querySelector('.agent-answer-tail')).toHaveTextContent(
        parent.answer!.message,
      ),
    );
    for (const node of container.querySelectorAll('.agent-prose')) {
      expect(node).not.toHaveTextContent(first.text);
      expect(node).not.toHaveTextContent(later.text);
    }
  },
);

test('private completion does not expose a data draft before the final question arrives', async () => {
  await i18n.changeLanguage('en');
  const running = { ...parent, status: 'running' as const, answer: null };
  const draft = 'The confirmed count is twelve demo shops.';
  const active = { ...turn, status: 'running' as const, model_calls: 2, draft };
  const { container, rerender } = render(view(running, active));
  expect(container).not.toHaveTextContent(draft);
  const completed = { ...active, status: 'completed' as const, draft: '' };
  rerender(view(running, completed));
  expect(container).not.toHaveTextContent(draft);
  rerender(view(parent, completed));
  await waitFor(() =>
    expect(container.querySelector('.agent-answer-tail')).toHaveTextContent(parent.answer!.message),
  );
  expect(container.querySelector('.agent-answer-tail .model-word')).toBeNull();
  rerender(view(running, { ...completed, withheld: 'access.narrowed' }));
  expect(container).not.toHaveTextContent(draft);
  rerender(view(running, completed));
  expect(container).not.toHaveTextContent(draft);
});

test.each([false, true])(
  'completion preserves the public preface without exposing a calculation draft with the same prefix (%s)',
  async (laterCall) => {
    await i18n.changeLanguage('en');
    const running = { ...parent, status: 'running' as const, answer: null };
    const fragment = 'I will count';
    const preface = {
      sequence: 1,
      source: 'agent' as const,
      kind: 'preface',
      text: 'I will count the demo shops.',
    };
    const initial = {
      ...turn,
      status: 'running' as const,
      model_calls: 1,
      narration: laterCall ? [preface] : [],
      draft: laterCall ? '' : fragment,
    };
    const { container, rerender } = render(view(running, initial, []));
    const active = { ...initial, model_calls: laterCall ? 2 : 1, draft: fragment };
    rerender(view(running, active, []));
    rerender(
      view(running, {
        ...active,
        status: 'completed',
        narration: [preface],
        draft: '',
      }),
    );
    const tail = container.querySelector('.agent-answer-tail .agent-prose');
    expect(tail).toBeNull();
    expect(container).toHaveTextContent(preface.text);
  },
);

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
    expect(container.querySelectorAll('.agent-results .answer-slot')).toHaveLength(2),
  );
  expect(screen.getByText('Which demo region?')).toBeVisible();
  expect(screen.getByRole('radio', { name: /East/ })).toBeDisabled();
  expect(screen.getByText(pendingSibling.question)).toBeVisible();
  const readyCard = container.querySelector('[data-result-id="calculation"] .answer-slot');
  const place = container.querySelector('[data-place="still-running"]')!;
  expect(place.querySelector('.report-result-state')).toHaveTextContent('계산 중');
  // The private turn may be final before its public parent projection catches up.
  rerender(view(runningParent, turn, children));
  expect(screen.getByRole('radio', { name: /East/ })).toBeEnabled();
  expect(container.querySelector('.agent-turn[data-active]')).toBeNull();
  expect(container.querySelector('[data-result-id="calculation"] .answer-slot')).toBe(readyCard);
  expect(container.querySelector('[data-place="still-running"]')).toBe(place);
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
  // It comes in where its place was.
  expect(container.querySelector('[data-result-id="still-running"]')).toBe(place);
  expect(container.querySelector('.report-result-state')).toBeNull();
  expect(screen.getByText('Remaining shops')).toBeVisible();
});

test('fresh running and clarified child states replace stale ready-event copies', async () => {
  const stale = part(pendingSibling.id, '999', 0);
  const { container, rerender } = render(
    view(parent, turn, [pendingSibling, choiceSibling], ready(stale)),
  );
  const waits = () => container.querySelector('[data-place="still-running"]');
  expect(container.querySelectorAll('.agent-results .answer-slot')).toHaveLength(1);
  expect(waits()).toHaveTextContent('계산 중');
  expect(screen.queryByText('999', { exact: true })).toBeNull();
  rerender(
    view(parent, turn, [pendingSibling, { ...choiceSibling, status: 'clarified' }], ready(stale)),
  );
  expect(screen.queryByRole('radio', { name: /East/ })).toBeNull();
  await userEvent.click(screen.getByRole('button', { name: '선택 기록' }));
  expect(within(screen.getByRole('dialog')).getByText('선택한 답변을 제출했습니다.')).toBeVisible();
  expect(waits()).toHaveTextContent('계산 중');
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
    expect(screen.queryByText('999', { exact: true })).toBeNull();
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

test('multiple pending children share one form while finished and running siblings keep their places', async () => {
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
  expect(container.querySelector('[data-place="west"]')).toHaveTextContent('계산 중');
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

test('unrecognized scope metadata keeps its fallback beside one valid choice, each in its own card', () => {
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
  expect(container.querySelector('[data-result-id="unknown-scope"] .clarify')).toBeInTheDocument();
  expect(container.querySelector('[data-result-id="calculation"] .clarify')).toBeInTheDocument();
  expect(container.querySelector('.clarification-group')).toBeNull();
});

test('one question back is answered in its own card, with no step to look it over', async () => {
  const user = userEvent.setup();
  const asking: Question = {
    ...result,
    status: 'needs_clarification',
    answer: {
      ...result.answer!,
      status: 'needs_clarification',
      clarification: {
        kind: 'choice',
        term: 'scope',
        question: 'Which purchase scope?',
        options: [
          { label: 'Approved only', description: '', meaning: '', refers: [] },
          { label: 'All of them', description: '', meaning: '', refers: [] },
        ],
      },
    },
  };
  const act = { ...actions, reply: vi.fn(), replyBatch: vi.fn() };
  const drawn = (results: Question[], over: Partial<ComponentProps<typeof AgentExchange>> = {}) => (
    <AgentExchange
      exchange={{ question: parent, turn, results }}
      replying={false}
      canEdit={false}
      suggestions={[]}
      snapshot={undefined}
      act={act}
      {...over}
    />
  );
  const { container, rerender } = render(drawn([asking]));
  expect(screen.queryByRole('tab')).toBeNull();
  expect(container.querySelector('.clarify-subject')).toBeNull();
  await user.click(screen.getByRole('radio', { name: /All of them/ }));
  expect(act.reply).not.toHaveBeenCalled();
  await user.dblClick(screen.getByRole('button', { name: '답하기' }));
  expect(act.reply).toHaveBeenCalledExactlyOnceWith(asking.id, { option: 1, remember: false });
  expect(act.replyBatch).not.toHaveBeenCalled();
  // Not taken: the choice stands as it was, to be sent again.
  rerender(drawn([asking], { replying: true }));
  rerender(drawn([asking], { replyFailedFor: asking.id }));
  expect(screen.getByRole('radio', { name: /All of them/ })).toBeChecked();
  expect(screen.getByRole('alert')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: '답하기' })).toBeEnabled();
  // Beside another result of the same request, it says which of them it asks about.
  rerender(drawn([asking, { ...result, id: 'other' }]));
  expect(container.querySelector('.clarify-subject')).toHaveTextContent(asking.question);
});

const emptyResult = (id: string, label: string): Question => ({
  ...result,
  id,
  question: label,
  answer: {
    ...result.answer!,
    question: label,
    engine: 'queryspec',
    rows: [],
    notes: [{ code: 'saved.row_scope', params: {}, text: `Saved scope for ${label}` }],
  },
});

const resultView = (
  children: Question[],
  act: SlotActions = actions,
  own: Question = parent,
  ownTurn: AgentTurn = turn,
) => (
  <AgentExchange
    exchange={{ question: own, turn: ownTurn, results: children }}
    replying={false}
    canEdit={false}
    suggestions={[]}
    snapshot={undefined}
    act={act}
  />
);

test('normal empty results share a table and mount only the requested original detail card', async () => {
  const user = userEvent.setup();
  const east = emptyResult('empty-east', 'East purchase records');
  const west = emptyResult('empty-west', 'West purchase records');
  const openDesk = vi.fn();
  const { container } = render(resultView([east, west], { ...actions, openDesk }));
  const compact = container.querySelector<HTMLElement>('.empty-results')!;
  expect(within(compact).getByRole('table')).toBeVisible();
  expect(compact.querySelectorAll('.empty-results-row')).toHaveLength(2);
  expect(compact.querySelector<HTMLElement>('.answer-slot')).toBeNull();
  const eastRow = compact.querySelector<HTMLElement>('[data-question-id="empty-east"]')!;
  await user.click(within(eastRow).getByRole('button'));
  const eastDetails = within(compact).getByRole('region', { name: east.question });
  expect(eastDetails.querySelector<HTMLElement>('.answer-slot')).toBeInTheDocument();
  expect(compact.querySelectorAll('.answer-slot')).toHaveLength(1);
  await user.click(within(eastDetails).getByRole('button', { name: '해석 노트 1' }));
  const notes = await screen.findByRole('dialog', { name: '이 답을 어떻게 읽고 셌는지' });
  expect(within(notes).getByText(east.answer!.notes[0].text)).toBeVisible();
  expect(within(notes).queryByText(west.answer!.notes[0].text)).toBeNull();
  await user.click(within(notes).getByRole('button', { name: '닫기' }));
  await user.click(within(eastDetails).getByRole('button', { name: '자세히 보기' }));
  expect(openDesk).toHaveBeenLastCalledWith(east.id);

  const westRow = compact.querySelector<HTMLElement>('[data-question-id="empty-west"]')!;
  await user.click(within(westRow).getByRole('button'));
  expect(eastDetails.querySelector<HTMLElement>('.answer-slot')).toBeNull();
  const westDetails = within(compact).getByRole('region', { name: west.question });
  await user.click(within(westDetails).getByRole('button', { name: '자세히 보기' }));
  expect(openDesk).toHaveBeenLastCalledWith(west.id);
  expect(openDesk).toHaveBeenCalledTimes(2);
});

test.each(['period.no_data', 'period.covered_until'])(
  'unconfirmed and %s results retain visible warnings outside the compact empty table',
  (code) => {
    const east = emptyResult('empty-east', 'East purchase records');
    const west = emptyResult('empty-west', 'West purchase records');
    const doubtful: Question = {
      ...emptyResult('doubtful', 'Unconfirmed purchase records'),
      answer: {
        ...result.answer!,
        engine: 'queryspec',
        rows: [],
        fallthrough: [
          {
            engine: 'queryspec',
            kind: 'doubted',
            sql: result.answer!.sql,
            reason: 'The selected population differs.',
          },
        ],
      },
    };
    const missing: Question = {
      ...emptyResult('missing-period', 'Unavailable period'),
      answer: {
        ...result.answer!,
        rows: [],
        notes: [
          {
            code,
            params: { start: '2026-07-01', end: '2026-10-10', newest: '2026-07-29' },
            text: 'The requested period is not fully loaded.',
          },
        ],
      },
    };
    const { container } = render(resultView([east, doubtful, missing, west]));
    expect(
      [...container.querySelectorAll('.empty-results-row')].map((row) =>
        row.getAttribute('data-question-id'),
      ),
    ).toEqual([east.id, west.id]);
    expect(
      container.querySelector<HTMLElement>('[data-result-id="doubtful"] .answer-slot'),
    ).toBeInTheDocument();
    expect(
      container.querySelector<HTMLElement>(
        '[data-result-id="doubtful"] [data-quality="unconfirmed"]',
      ),
    ).toBeVisible();
    expect(
      container.querySelector<HTMLElement>(
        '[data-result-id="missing-period"] .answer-availability',
      ),
    ).toBeVisible();
  },
);

test('revoking an expanded empty result removes its row, original detail, and open note dialog', async () => {
  const user = userEvent.setup();
  const east = emptyResult('empty-east', 'East purchase records');
  const west = emptyResult('empty-west', 'West purchase records');
  const north = emptyResult('empty-north', 'North purchase records');
  const { container, rerender } = render(resultView([east, west, north]));
  const row = container.querySelector<HTMLElement>(
    '.empty-results-row[data-question-id="empty-east"]',
  )!;
  await user.click(within(row).getByRole('button'));
  const detail = screen.getByRole('region', { name: east.question });
  await user.click(within(detail).getByRole('button', { name: '해석 노트 1' }));
  expect(await screen.findByText(east.answer!.notes[0].text)).toBeVisible();
  rerender(resultView([{ ...east, withheld: 'source.access' }, west, north]));
  expect(
    container.querySelector<HTMLElement>('.empty-results-row[data-question-id="empty-east"]'),
  ).toBeNull();
  expect(container.querySelectorAll('.empty-results-row')).toHaveLength(2);
  expect(screen.queryByText(east.answer!.notes[0].text)).toBeNull();
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(container.textContent).not.toContain(east.question);
});

test('one applied condition replaces three repeated individual condition blocks', async () => {
  const applied = { term: 'Purchase scope', meaning: 'Only the selected account.' };
  const own = { ...parent, applied_answer: applied };
  const first = { ...result, id: 'first', applied_answer: applied };
  const second = { ...result, id: 'second', applied_answer: applied };
  const { container } = render(resultView([first, second], actions, own));
  const summary = container.querySelector<HTMLDetailsElement>('.applied-conditions')!;
  expect(container.querySelectorAll('.applied-answer-note')).toHaveLength(1);
  expect(summary.open).toBe(false);
  expect(summary.querySelectorAll('.applied-answer-detail p')).toHaveLength(1);
  expect(screen.queryByText('이 질문에만 쓴 답')).toBeNull();
  await userEvent.click(within(summary).getByText('이번 조회에 적용한 조건'));
  expect(within(summary).getByText(applied.term)).toBeVisible();
  expect(summary).toHaveTextContent(applied.meaning);
});

test('different applied meanings remain distinct and separate exchanges never merge conditions', async () => {
  const first = {
    ...result,
    id: 'first',
    question: 'Count approved requests',
    applied_answer: { term: 'Scope', meaning: 'Only approved requests.' },
  };
  const second = {
    ...result,
    id: 'second',
    question: 'Count all readable requests',
    applied_answer: { term: 'Scope', meaning: 'All readable requests.' },
  };
  const other = { ...result, id: 'other', applied_answer: first.applied_answer };
  const { container } = render(
    <>
      {resultView([first, second])}
      {resultView(
        [other],
        actions,
        { ...parent, id: 'another-turn' },
        { ...turn, id: 'another-turn' },
      )}
    </>,
  );
  const summaries = [...container.querySelectorAll<HTMLDetailsElement>('.applied-conditions')];
  expect(summaries).toHaveLength(2);
  expect(summaries[0].querySelectorAll('.applied-answer-detail p')).toHaveLength(2);
  expect(summaries[1].querySelectorAll('.applied-answer-detail p')).toHaveLength(1);
  await userEvent.click(summaries[0].querySelector<HTMLElement>('summary')!);
  const firstCondition = within(summaries[0])
    .getByText(`적용 대상: ${first.question}`)
    .closest('p')!;
  const secondCondition = within(summaries[0])
    .getByText(`적용 대상: ${second.question}`)
    .closest('p')!;
  expect(firstCondition).toBeVisible();
  expect(firstCondition).toHaveTextContent(first.applied_answer.meaning);
  expect(firstCondition).not.toHaveTextContent(second.applied_answer.meaning);
  expect(secondCondition).toBeVisible();
  expect(secondCondition).toHaveTextContent(second.applied_answer.meaning);
  expect(secondCondition).not.toHaveTextContent(first.applied_answer.meaning);
  expect(summaries[1].open).toBe(false);
});

test('an unconfirmed result keeps its warning visible while reason, reviewer and actions are folded', async () => {
  const user = userEvent.setup();
  const openDesk = vi.fn();
  const reason =
    'The result used a broader request population. The grouping also included requests whose approval status was not established. These saved details need review before this empty result can be used.';
  const issue = 'The query did not retain the requested approval condition.';
  const doubtful: Question = {
    ...result,
    id: 'doubtful',
    question: 'Review these purchase records',
    answer: {
      ...result.answer!,
      engine: 'queryspec',
      rows: [],
      reason_shown: reason,
      fallthrough: [
        { engine: 'queryspec', kind: 'doubted', sql: result.answer!.sql, reason: issue },
      ],
    },
  };
  const { container } = render(resultView([doubtful], { ...actions, openDesk }));
  const card = container.querySelector<HTMLElement>('[data-result-id="doubtful"]')!;
  expect(
    within(card).getByText(
      '조회 결과를 확정하지 못했습니다. 이 결과만으로 기록이 없다고 판단할 수 없습니다.',
    ),
  ).toBeVisible();
  const disclosure = card.querySelector<HTMLDetailsElement>('.answer-review-details')!;
  const explanation = disclosure.querySelector<HTMLElement>('.answer-reason')!;
  const reviewedBy = disclosure.querySelector<HTMLElement>('.answer-engine')!;
  const footer = disclosure.querySelector<HTMLElement>('.answer-footer')!;
  expect(disclosure.open).toBe(false);
  expect(explanation).toHaveTextContent(reason);
  expect(reviewedBy).toHaveTextContent(issue);
  expect(explanation).not.toBeVisible();
  expect(reviewedBy).not.toBeVisible();
  expect(footer).not.toBeVisible();
  await user.click(within(card).getByText('검토 사유와 근거 보기'));
  expect(explanation).toBeVisible();
  expect(reviewedBy).toBeVisible();
  expect(footer).toBeVisible();
  await user.click(within(footer).getByRole('button', { name: '자세히 보기' }));
  expect(openDesk).toHaveBeenCalledExactlyOnceWith(doubtful.id);
});

test('a pending request reveals certified results while keeping uncertified siblings held', () => {
  const first = part('east', '7', 0);
  const second = part('west', '5', 1);
  const draw = (holdResults: boolean) => (
    <AgentExchange
      exchange={{
        question: parent,
        turn,
        results: [first.question, second.question, choiceSibling, pendingSibling],
      }}
      live={ready(first, second)}
      holdResults={holdResults}
      replying={false}
      canEdit={false}
      suggestions={[]}
      snapshot={undefined}
      act={actions}
    />
  );
  const { container, rerender } = render(draw(true));
  expect(screen.getByText('Shops east')).toBeVisible();
  expect(screen.getByText('Shops west')).toBeVisible();
  expect(screen.queryByText('There are twelve demo shops.')).toBeNull();
  expect(
    container.querySelector(`[data-result-id="${pendingSibling.id}"] .question-progress`),
  ).toBeNull();
  expect(container.querySelector(`[data-result-id="${choiceSibling.id}"]`)).toBeInTheDocument();
  rerender(draw(false));
  expect(screen.getByText('Shops east')).toBeVisible();
  expect(screen.getByText('Shops west')).toBeVisible();
});

test('latest child state withdraws cached certification during a running request', () => {
  const first = part('east', '7', 0);
  const active = { ...turn, status: 'running' as const, finished_at: null };
  const running = { ...parent, status: 'running' as const, answer: null };
  const draw = (child: Question) => view(running, active, [child], ready(first));
  const { container, rerender } = render(draw(first.question));
  expect(screen.getByText('Shops east')).toBeVisible();
  for (const child of [
    { ...first.question, withheld: 'source.access' },
    { ...first.question, cancel_requested: true },
    { ...first.question, status: 'running' as const, answer: null },
    { ...first.question, status: 'needs_clarification' as const, answer: null },
    ...['across.figures_unmet', 'service.assumed'].map((code) => ({
      ...first.question,
      answer: { ...first.question.answer!, notes: [{ code, params: {}, text: '' }] },
    })),
    {
      ...first.question,
      answer: {
        ...first.question.answer!,
        refusal: { code: 'review.unresolved_empty' },
      },
    },
  ]) {
    rerender(draw(child));
    expect(container.querySelector('[data-certified-result]')).toBeNull();
    expect(screen.queryByText('Shops east')).toBeNull();
  }
});

test.each([1, 3, 8])(
  'cached revision %i cannot replace a withdrawn or revised result',
  (revision) => {
    const first = part('east', '771', 0);
    first.question = { ...first.question, revision };
    const active = { ...turn, status: 'running' as const, finished_at: null };
    const running = { ...parent, status: 'running' as const, answer: null };
    const live = ready(first);
    const saved = { ...first.question, revision: 3 };
    const draw = (child: Question) => view(running, active, [child], live);
    const { container, rerender } = render(draw(first.question));
    expect(screen.getByText('Shops east')).toBeVisible();
    for (const withdrawn of [
      { ...saved, withheld: 'access.narrowed', answer: null },
      { ...saved, cancel_requested: true },
      { ...saved, status: 'cancelled' as const, answer: null },
      { ...saved, status: 'failed' as const, answer: null },
      { ...saved, status: 'running' as const, answer: null, projection_scope: 'narrow' },
      {
        ...saved,
        answer: { ...saved.answer!, notes: [{ code: 'service.assumed', params: {}, text: '' }] },
      },
    ]) {
      rerender(draw(withdrawn));
      expect(container.querySelector('[data-certified-result]')).toBeNull();
      expect(screen.queryByText('Shops east')).toBeNull();
    }
    const current = {
      ...saved,
      projection_scope: 'narrow',
      answer: { ...saved.answer!, columns: ['Allowed only'], rows: [['36']] },
    };
    rerender(draw(current));
    expect(screen.queryByText('Shops east')).toBeNull();
    expect(screen.getByText('Allowed only')).toBeVisible();
    const restored = {
      ...saved,
      revision: 4,
      answer: { ...saved.answer!, columns: ['Confirmed again'], rows: [['79']] },
    };
    rerender(draw(restored));
    expect(screen.getByText('Confirmed again')).toBeVisible();
    expect(screen.queryByText('Shops east')).toBeNull();
    expect(screen.queryByText('Allowed only')).toBeNull();
  },
);

test('an event must advance an unfinished calculation in the same scope', () => {
  const first = part('east', '771', 0);
  const active = { ...turn, status: 'running' as const, finished_at: null };
  const running = { ...parent, status: 'running' as const, answer: null };
  const saved = { ...first.question, revision: 2, status: 'running' as const, answer: null };
  const draw = (changes: Partial<Question>) =>
    view(
      running,
      active,
      [saved],
      ready({ ...first, question: { ...first.question, revision: 3, ...changes } }),
    );
  const { container, rerender } = render(draw({}));
  expect(screen.getByText('Shops east')).toBeVisible();
  for (const change of [
    { revision: 2 },
    { revision: undefined },
    { projection_scope: 'prior' },
    { conversation_id: 'elsewhere' },
    { agent_turn_id: 'elsewhere' },
  ]) {
    rerender(draw(change));
    expect(container.querySelector('[data-certified-result]')).toBeNull();
  }
  rerender(draw({ projection_scope: '' }));
  expect(screen.getByText('Shops east')).toBeVisible();
});

test('replaying a calculation cannot repopulate a removed preview under a different scope or at the same revision', async () => {
  const event = calculation();
  const active = {
    ...turn,
    status: 'running' as const,
    calculation_previews: [
      {
        part_id: event.part_id,
        call_id: event.call_id,
        preview_id: event.preview_id,
        ready_at: event.ready_at,
      },
    ],
  };
  const running = { ...parent, status: 'running' as const, answer: null };
  const live = advanceLive(undefined, event, 0);
  const draw = (child: Question) => view(running, active, [child], live);
  const pending = { ...event.question, calculation_preview: null };
  const { container, rerender } = render(draw({ ...pending, revision: 1 }));
  await openCheckedCalculations(container);
  expect(container.querySelector('[data-calculation-preview]')).not.toBeNull();
  for (const cleared of [pending, { ...pending, revision: 1, projection_scope: 'narrow' }]) {
    await flush(async () => rerender(draw(cleared)));
    expect(container.querySelector('[data-calculation-preview]')).toBeNull();
    expect(container.querySelector('details.agent-checked-calculations')).toBeNull();
  }
  rerender(
    draw({
      ...event.question,
      revision: 3,
      calculation_preview: {
        ...event.question.calculation_preview!,
        answer: { ...result.answer!, columns: ['Confirmed preview'], rows: [['79']] },
      },
    }),
  );
  await waitFor(() =>
    expect(container.querySelector('details.agent-checked-calculations')).not.toBeNull(),
  );
  await openCheckedCalculations(container);
  expect(screen.getByText('Confirmed preview')).toBeVisible();
  expect(screen.queryByText('Demo shops')).toBeNull();
});

test('an uncertified completed child and a ready event for another turn stay hidden', () => {
  const active = { ...turn, status: 'running' as const, finished_at: null };
  const running = { ...parent, status: 'running' as const, answer: null };
  const other = { ...part('east', '7', 0), turn_id: 'other-turn' };
  const { container } = render(view(running, active, [result], ready(other)));
  expect(container.querySelector('.agent-results')).toBeNull();
  expect(screen.queryByText('Demo shops')).toBeNull();
});

test('holding a direct answer keeps the original question without exposing its result', () => {
  const draw = (holdResults: boolean) => (
    <AgentExchange
      exchange={{ question: result, results: [] }}
      holdResults={holdResults}
      replying={false}
      canEdit={false}
      suggestions={[]}
      snapshot={undefined}
      act={actions}
    />
  );
  const { rerender } = render(draw(true));
  expect(screen.getByText(result.question)).toBeVisible();
  expect(screen.queryByText('Demo shops')).toBeNull();
  rerender(draw(false));
  expect(screen.getByText('Demo shops')).toBeVisible();
});

test('current choices follow saved source branches across replies and reversed ready events', async () => {
  const original = { ...parent, id: 'original', parts: ['original-split'] };
  const split = {
    ...parent,
    id: 'original-split',
    status: 'split' as const,
    agent_turn_id: original.id,
    parts: ['source-ledger', 'source-alpha', 'source-bravo'],
  };
  const sources = ['ledger', 'alpha', 'bravo'].map((id) => ({
    ...result,
    id: `source-${id}`,
    parent_id: split.id,
    agent_turn_id: original.id,
    status: 'clarified' as const,
  }));
  const choices = ['ledger', 'alpha', 'bravo'].map((id) => ({
    ...result,
    id,
    question: `Choose ${id}`,
    term_answer: { question_id: `source-${id}`, option: 0, text: null },
    status: 'needs_clarification' as const,
    answer: {
      ...result.answer!,
      status: 'needs_clarification' as const,
      clarification: {
        kind: 'choice' as const,
        term: 'scope',
        question: `Which scope for ${id}?`,
        options: [{ label: 'Our company', description: '', meaning: '', refers: [] }],
      },
    },
  }));
  const reversed = [...choices].reverse();
  const chosen = { ...parent, parts: reversed.map((choice) => choice.id) };
  const completed = { ...turn, question_ids: chosen.parts };
  const fullThread = [original, split, ...sources, chosen, ...choices];
  const questionOrder = new Map(
    orderRequestResults(choices, fullThread).map((choice, index) => [choice.id, index]),
  );
  const events = reversed.map((choice, index) => ({
    ...part(choice.id, '', index, choices.length),
    question: choice,
  }));
  const draw = (results: Question[], live: LiveTurn | undefined) => (
    <AgentExchange
      exchange={{ question: chosen, turn: completed, results }}
      questionOrder={questionOrder}
      holdResults
      live={live}
      replying={false}
      canEdit={false}
      suggestions={[]}
      snapshot={undefined}
      act={{ ...actions, replyBatch: vi.fn() }}
    />
  );
  const { container, rerender } = render(draw(choices, ready(...events)));
  const shownIds = () =>
    [...container.querySelectorAll('.clarification-group-tab-content[data-question-id]')].map(
      (tab) => tab.getAttribute('data-question-id'),
    );
  expect(shownIds()).toEqual(['ledger', 'alpha', 'bravo']);
  expect(screen.getByRole('tab', { name: choices[0].question })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  await userEvent.click(screen.getByRole('tab', { name: choices[1].question }));
  await userEvent.click(screen.getByRole('radio', { name: 'Our company' }));
  // A refreshed stored list and a replayed stream retain the active tab and its local draft.
  rerender(draw(reversed, ready(...events.reverse())));
  expect(shownIds()).toEqual(['ledger', 'alpha', 'bravo']);
  expect(screen.getByRole('tab', { name: choices[1].question })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  expect(screen.getByRole('radio', { name: 'Our company' })).toBeChecked();
});

const evidenceResult = (id: string): Question => ({
  ...result,
  id,
  question: `Calculation ${id}`,
  answer: { ...result.answer!, engine: 'direct', sql: `SELECT '${id}' AS result` },
});

test('the settled line opens the answer explorer on how the calculation was made, with no popup', async () => {
  const calculation = evidenceResult('A');
  const openDesk = vi.fn();
  const { container } = render(
    view(parent, turn, [calculation], undefined, { ...actions, openDesk }),
  );
  const line = progressLine(container)!;
  expect(line).toHaveAccessibleName(/진행 흐름 보기/);
  expect(container).not.toHaveTextContent(calculation.answer!.sql);
  await userEvent.click(line);
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(openDesk).toHaveBeenCalledExactlyOnceWith('A', 'process');
});

test('with several calculations the line opens the first one with details', async () => {
  const openDesk = vi.fn();
  const { container } = render(
    view(parent, turn, [evidenceResult('A'), evidenceResult('B')], undefined, {
      ...actions,
      openDesk,
    }),
  );
  await userEvent.click(progressLine(container)!);
  expect(openDesk).toHaveBeenCalledExactlyOnceWith('A', 'process');
});

test.each(['child', 'turn'] as const)(
  'losing access to the %s withdraws its details link and reuses no cached ready result',
  (kind) => {
    const calculation = evidenceResult('A');
    const cached = part(calculation.id, '999', 0);
    const { container, rerender } = render(view(parent, turn, [calculation], ready(cached)));
    expect(progressLine(container)).not.toBeNull();
    rerender(
      view(
        parent,
        kind === 'turn' ? { ...turn, withheld: 'access.narrowed' } : turn,
        kind === 'child' ? [{ ...calculation, withheld: 'access.narrowed' }] : [calculation],
        ready(cached),
      ),
    );
    expect(screen.queryByText('999', { exact: true })).toBeNull();
    expect(progressLine(container)).toBeNull();
  },
);

test('progress has no details link for unfinished or withheld calculations', () => {
  const { container } = render(
    view(parent, turn, [
      { ...evidenceResult('running'), status: 'running' },
      { ...evidenceResult('private'), withheld: 'access.narrowed' },
    ]),
  );
  expect(container.querySelector('.current-stage-settled')).not.toBeNull();
  expect(progressLine(container)).toBeNull();
});

test('a request holding its results cannot open their details through progress', () => {
  const { container } = render(
    <AgentExchange
      exchange={{ question: parent, turn, results: [evidenceResult('held')] }}
      holdResults
      replying={false}
      canEdit={false}
      suggestions={[]}
      snapshot={undefined}
      act={actions}
    />,
  );
  expect(progressLine(container)).toBeNull();
});

test('a held request waiting on the person says it waits for the choice, not that results load', () => {
  const draw = (requestChoosing: boolean) => (
    <AgentExchange
      exchange={{ question: { ...parent, status: 'chat' }, turn, results: [] }}
      holdResults
      ownsRequestProgress
      requestChoosing={requestChoosing}
      replying={false}
      canEdit={false}
      suggestions={[]}
      snapshot={undefined}
      act={actions}
    />
  );
  const { container, rerender } = render(draw(false));
  const workspace = screen.getByRole('region', { name: '답변 진행' });
  expect(within(workspace).getByRole('status')).toHaveTextContent('결과 불러오는 중');
  rerender(draw(true));
  expect(within(workspace).getByRole('status')).toHaveTextContent('선택을 기다리는 중');
  expect(within(workspace).getByRole('status')).not.toHaveTextContent('결과 불러오는 중');
  expect(container.querySelector('.agent-workspace[data-active]')).toBeNull();
});
