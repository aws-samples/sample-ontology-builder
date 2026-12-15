import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { afterEach, vi } from 'vitest';
import { useState } from 'react';
import { HeaderSlotContext } from '../../app/HeaderSlot';
import { setAnswerer } from '../../lib/answerStream';
import { setAgentChat } from '../../lib/agentChat';
import { keys } from '../../lib/query-keys';
import { ProjectPage } from './ProjectPage';
import { sideKnowledge, knowledgePage } from '../../test-knowledge';
import { waitUntil } from '../../test-wait';

/** A reply's words as said, though a reply arriving now draws them a group at a time. */
const saying =
  (words: string) =>
  (_: string, element: Element | null): boolean =>
    element?.matches('.reveal-words') === true && element.textContent === words;

const project = { id: 'p1', name: '게임 분석', description: '', role: 'owner' };
const source = {
  id: 'source-1',
  project_id: 'p1',
  kind: 'athena_glue',
  name: '게임 DW',
  config: { databases: ['dw', 'meta'], table_bucket: '', catalog: '' },
  capture: { table_count: 17, captured_at: '2026-09-23T00:00:00Z' },
  last_error: '',
};

const snapshot = {
  version: 3,
  tables: [
    {
      id: 'dw.sales',
      source_id: 'source-1',
      database: 'dw',
      name: 'sales',
      label: '매출내역',
      description: '결제 한 건',
      role: 'event',
      grain: '결제 1건',
      temporal_partition_keys: ['base_dt'],
      latest_partition: { base_dt: '2026-07-29' },
      rows: 46785,
      columns: [],
      key_columns: ['base_dt', 'id'],
      key_verified: true,
    },
  ],
  joins: [],
  code_domains: [],
  metrics: [],
};

type Question = {
  id: string;
  conversation_id?: string;
  question: string;
  asked_at: string;
  status: string;
  answer: unknown;
  error: string;
  cancel_requested?: boolean;
};

/** The page with the top bar's slot around it, as the app shell gives it. */
function WithHeader() {
  const [slot, setSlot] = useState<HTMLElement | null>(null);
  return (
    <HeaderSlotContext.Provider value={slot}>
      <div ref={setSlot} />
      <ProjectPage />
    </HeaderSlotContext.Provider>
  );
}

function renderPage(
  sources: unknown[],
  role = 'owner',
  questions: Question[] = [],
  analyses: unknown[] = [],
  entry = '/projects/p1',
  client = new QueryClient(),
) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const side = sideKnowledge(url);
      if (side) return side;
      if (failing && url.endsWith('/knowledge/versions')) return new Promise<Response>(() => {});
      if (url.endsWith('/sources')) {
        if (holdSources) await holdSources;
        return Response.json({ sources });
      }
      if (url.endsWith('/question-options')) {
        if (holdOptions) await holdOptions;
        if (optionsFail)
          return Response.json({ detail: 'Question options unavailable' }, { status: 503 });
        return Response.json(questionOptions);
      }
      if (url.endsWith('/cancel') && init?.method === 'POST') {
        const id = /\/questions\/([\w-]+)\/cancel$/.exec(url)![1];
        cancels.push(id);
        // Recorded on the question, as the API records it while it runs.
        const at = questions.findIndex((q) => q.id === id);
        questions[at] = { ...questions[at], cancel_requested: true };
        return Response.json(questions[at]);
      }
      if (url.endsWith('/document-collections'))
        return Response.json({ collections: collectionItems });
      if (url.split('?')[0].endsWith('/documents')) return Response.json({ documents: [] });
      if (url.split('?')[0].endsWith('/knowledge/decisions'))
        return Response.json({ items: [], total: 0, next: null, budget_exceeded: false });
      const listed = (sources as { id: string }[]).find((s) => url.endsWith(`/sources/${s.id}`));
      if (listed) return Response.json(listed);
      if (url.endsWith('/sources/source-1')) return Response.json(source);
      if (url.endsWith('/knowledge/pages')) {
        if (holdKnowledge) await holdKnowledge;
        return sources.length
          ? knowledgePage({
              version: { version: 3, applied: 'automatic', created_at: '2026-09-24T00:00:00Z' },
              snapshot,
            })
          : Response.json({ detail: '아직 적용된 지식이 없습니다.' }, { status: 404 });
      }
      if (url.endsWith('/reply')) {
        const body = JSON.parse(String(init?.body));
        replies.push(body);
        const id = /\/questions\/([\w-]+)\/reply$/.exec(url)![1];
        const at = questions.findIndex((question) => question.id === id);
        const original = questions[at];
        questions[at] = { ...original, status: 'clarified' };
        const continued = {
          ...original,
          id: `${id}-reply`,
          asked_at: new Date().toISOString(),
          status: 'running',
          answer: null,
          term_answer: {
            question_id: id,
            option: body.option ?? null,
            text: body.text ?? null,
            remember: body.remember ?? false,
          },
        };
        questions.push(continued);
        return Response.json(continued, { status: 202 });
      }
      if (url.endsWith('/conversations')) {
        return Response.json({
          conversations: questions.length
            ? [
                {
                  id: 'c1',
                  title: questions[0].question,
                  created_at: '',
                  updated_at: new Date().toISOString(),
                },
              ]
            : [],
        });
      }
      if (url.endsWith('/conversations/c1/questions')) {
        if (conversationReadFailure instanceof Error) throw conversationReadFailure;
        if (conversationReadFailure)
          return Response.json(
            { detail: 'Conversation unavailable' },
            { status: conversationReadFailure },
          );
        return Response.json({ questions });
      }
      const one = /\/questions\/([\w-]+)$/.exec(url);
      if (one && !init?.method) return Response.json(questions.find((q) => q.id === one[1]));
      if (url.endsWith('/questions') && init?.method === 'POST') {
        if (holdAsk) await holdAsk;
        const body = JSON.parse(String(init.body));
        asks.push(body);
        const asked = body.question;
        questions.unshift({
          id: 'q1',
          question: asked,
          conversation_id: 'c1',
          asked_at: new Date().toISOString(),
          status: 'running',
          answer: null,
          error: '',
        });
        return Response.json(questions[0], { status: 202 });
      }
      if (url.includes('/analyses')) return Response.json({ analyses });
      return Response.json({ ...project, role });
    }),
  );
  const router = createMemoryRouter([{ path: '/projects/:projectId', element: <WithHeader /> }], {
    initialEntries: [entry],
  });
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return router;
}

const replies: unknown[] = [];
// What each question asked of the API and each stop sent.
const asks: unknown[] = [];
const cancels: string[] = [];
const DEFAULT_MODEL = 'global.anthropic.claude-sonnet-5-5';
const DEEP_MODEL = 'global.anthropic.claude-opus-5-5';
// What the composer is offered (GET question-options).
let questionOptions = {
  models: [
    { id: DEFAULT_MODEL, label: 'Claude Sonnet 5.5', kind: 'balanced' },
    { id: DEEP_MODEL, label: 'Claude Opus 5.5', kind: 'deep' },
  ],
  default_model: DEFAULT_MODEL,
  stop: false,
  agent_chat: undefined as boolean | undefined,
};
// A question sent waits here before the API takes it, when set.
let holdAsk: Promise<void> | null = null;
// The sources' read waits here, when set.
let holdSources: Promise<void> | null = null;
let holdKnowledge: Promise<void> | null = null;
let holdOptions: Promise<void> | null = null;
let optionsFail = false;
// When set, what the page reads on the side fails or never answers.
let failing = false;
let collectionItems: unknown[] = [];
let conversationReadFailure: number | Error | null = null;

afterEach(() => {
  vi.unstubAllGlobals();
  replies.length = 0;
  asks.length = 0;
  cancels.length = 0;
  questionOptions = { ...questionOptions, stop: false, agent_chat: undefined };
  localStorage.removeItem('knoria-question-model');
  sessionStorage.removeItem('knoria-draft:p1:c1');
  holdAsk = null;
  holdSources = null;
  holdKnowledge = null;
  holdOptions = null;
  optionsFail = false;
  failing = false;
  collectionItems = [];
  conversationReadFailure = null;
  setAgentChat(undefined, false);
  vi.useRealTimers();
  setAnswerer(undefined, undefined);
});

const ANSWERER = 'arn:aws:bedrock-agentcore:ap-northeast-2:123456789012:runtime/knoria_answerer-x';

/** The answerer's stream, its events pushed by the test as the answer goes on. */
function answererStream() {
  const sent: unknown[] = [];
  const encoder = new TextEncoder();
  let controller: ReadableStreamDefaultController<Uint8Array> | null = null;
  const respond = (init?: RequestInit) => {
    sent.push(JSON.parse(String(init?.body)));
    return new Response(
      new ReadableStream<Uint8Array>({
        start(opened) {
          controller = opened;
        },
      }),
      { headers: { 'content-type': 'text/event-stream' } },
    );
  };
  const push = (event: unknown) =>
    controller!.enqueue(encoder.encode(`data: ${JSON.stringify(event)}\n\n`));
  return { sent, respond, push, close: () => controller!.close() };
}

test('with the answerer on, a question streams its steps and its answer, and is not polled', async () => {
  setAnswerer(ANSWERER, true);
  const questions: Question[] = [];
  renderPage([source], 'owner', questions);
  const stream = answererStream();
  const shown = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (url, init) =>
    String(url).startsWith('/answerer/') ? stream.respond(init) : shown(url, init),
  );
  const calls = () =>
    vi.mocked(fetch).mock.calls.map(([url, init]) => [String(url), init] as const);

  const box = await screen.findByLabelText('질문');
  await waitUntil(() => expect(box).toBeEnabled());
  await userEvent.type(box, '7월 매출{Enter}');
  await waitUntil(() =>
    expect(stream.sent).toEqual([
      {
        project_id: 'p1',
        question: '7월 매출',
        conversation_id: null,
        model_id: DEFAULT_MODEL,
        response_language: 'ko',
      },
    ]),
  );
  // Taken and recorded by the answerer, as the API would have.
  const taken = {
    id: 'q1',
    conversation_id: 'c1',
    question: '7월 매출',
    asked_at: new Date().toISOString(),
    status: 'running',
    answer: null,
    error: '',
  };
  questions.push(taken);
  act(() => stream.push({ type: 'accepted', question_id: 'q1', question: taken }));
  expect(await screen.findByRole('article', { name: '7월 매출' })).toBeInTheDocument();
  // A step as it happens, kept as the record keeps it.
  questions[0] = { ...taken, stage: 'queryspec', step: 'query' } as Question;
  act(() => stream.push({ type: 'stage', stage: 'queryspec', step: 'query', tried: [] }));
  expect(await screen.findByRole('status', { name: '생각 중' })).toBeInTheDocument();
  // Its conversation read, the question running in it; then longer than a running
  // question waits to be read again: it is not, while it streams.
  await waitUntil(() =>
    expect(calls().some(([url]) => url.endsWith('/conversations/c1/questions'))).toBe(true),
  );
  await new Promise((wait) => setTimeout(wait, 1500));
  expect(calls().filter(([url]) => url.endsWith('/questions/q1'))).toEqual([]);
  // The answer as stored.
  const answered = { ...taken, status: 'not_answerable', error: '모르는 표입니다.' };
  questions[0] = answered;
  act(() => {
    stream.push({ type: 'answer', question_id: 'q1', answer: null, question: answered });
    stream.push({ type: 'done', question_id: 'q1' });
    stream.close();
  });
  expect(await screen.findByText(saying('모르는 표입니다.'))).toBeInTheDocument();
  // Never asked of the API, never read again while it streamed.
  expect(calls().filter(([url, init]) => url.endsWith('/questions') && init?.method)).toEqual([]);
  expect(calls().filter(([url]) => url.endsWith('/questions/q1'))).toEqual([]);
});

test('with the answerer named but answerStream off, a question is asked of the API', async () => {
  setAnswerer(ANSWERER, false);
  renderPage([source]);
  const box = await screen.findByLabelText('질문');
  await waitUntil(() => expect(box).toBeEnabled());
  await userEvent.type(box, '7월 매출{Enter}');
  expect(await screen.findByRole('article', { name: '7월 매출' })).toBeInTheDocument();
  await waitUntil(() =>
    expect(
      vi.mocked(fetch).mock.calls.map(([url, init]) => [String(url), init?.method]),
    ).toContainEqual([expect.stringMatching(/\/questions$/), 'POST']),
  );
  expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).startsWith('/answerer/'))).toBe(
    false,
  );
});

test('with the answerer on, a reply to a question asked back is streamed too', async () => {
  setAnswerer(ANSWERER, true);
  const clarifying = {
    id: 'q1',
    conversation_id: 'c1',
    question: '하늘별 매출',
    asked_at: new Date().toISOString(),
    status: 'needs_clarification',
    error: '',
    answer: {
      status: 'needs_clarification',
      clarification: {
        term: '하늘별',
        question: "'하늘별'는 어떤 게임인가요?",
        options: [{ label: '아이언윙', description: '', meaning: 'IRON', refers: [] }],
      },
    },
  };
  renderPage([source], 'owner', [clarifying]);
  const stream = answererStream();
  const shown = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (url, init) =>
    String(url).startsWith('/answerer/') ? stream.respond(init) : shown(url, init),
  );
  await screen.findByRole('complementary', { name: '대화' });
  await userEvent.click(
    await screen.findByRole('button', { name: /^(?!.* (?:삭제|더보기)$).*하늘별 매출/ }),
  );
  await userEvent.click((await screen.findAllByRole('radio'))[0]);
  await userEvent.click(screen.getByRole('button', { name: '답하기' }));
  await waitUntil(() =>
    expect(stream.sent).toEqual([
      {
        project_id: 'p1',
        reply_to: 'q1',
        reply: { option: 0, remember: false },
        response_language: 'ko',
      },
    ]),
  );
  // Not through the API's reply.
  expect(replies).toEqual([]);
});

test('slow supporting reads do not delay the conversation or knowledge panel', async () => {
  failing = true;
  renderPage([source]);
  await waitUntil(() => expect(screen.getByLabelText('질문', { exact: true })).toBeEnabled());
  expect(screen.getByRole('button', { name: '지식 그래프 보기' })).toBeInTheDocument();
  expect(screen.getByLabelText('질문', { exact: true }).closest('form')).not.toHaveAttribute(
    'inert',
  );
  expect(
    screen.queryAllByRole('status').filter((s) => s.textContent === '프로젝트를 불러오는 중'),
  ).toHaveLength(0);
});

test('project access reveals the workspace while sources are pending without declaring it empty', async () => {
  let release = () => {};
  holdSources = new Promise((done) => (release = done));
  renderPage([source]);
  const box = screen.getByLabelText('질문', { exact: true });
  await waitUntil(() => expect(box.closest('form')).not.toHaveAttribute('inert'));
  expect(screen.queryByRole('heading', { name: '먼저 데이터를 이어 주세요' })).toBeNull();
  expect(box).toBeDisabled();
  expect(screen.queryByText('질문하면 대화가 여기에 남습니다.')).toBeNull();
  release();
  await waitUntil(() => expect(box).toBeEnabled());
  expect(screen.queryByRole('heading', { name: '먼저 데이터를 이어 주세요' })).toBeNull();
  expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).includes('/fallthroughs'))).toBe(
    false,
  );
});

test('a slow knowledge read permits a draft without submitting against an unready project', async () => {
  let release = () => {};
  holdKnowledge = new Promise((done) => (release = done));
  renderPage([source]);
  const box = screen.getByLabelText('질문', { exact: true });
  await waitUntil(() => expect(box).toBeEnabled());
  await userEvent.type(box, '7월 매출{Enter}');
  expect(screen.getByRole('button', { name: '질문 보내기' })).toBeDisabled();
  expect(asks).toEqual([]);
  expect(box).toHaveValue('7월 매출');
  release();
  await waitUntil(() => expect(screen.getByRole('button', { name: '질문 보내기' })).toBeEnabled());
  expect(box).toHaveValue('7월 매출');
  expect(asks).toEqual([]);
  await userEvent.type(box, '{Enter}');
  await waitUntil(() => expect(asks).toHaveLength(1));
});

test('the sources open from the knowledge panel, and a source on what its analysis learned', async () => {
  const router = renderPage([source]);

  await userEvent.click(await screen.findByRole('button', { name: '소스 보기' }));
  const row = within(screen.getByRole('dialog', { name: '소스' })).getByRole('button', {
    name: '데이터베이스 보기',
  });
  expect(await within(row).findByText('1')).toBeInTheDocument();
  await userEvent.click(row);

  const dialog = screen.getByRole('dialog', { name: '데이터베이스' });
  expect(within(dialog).getByText('dw · meta · 테이블 17개')).toBeInTheDocument();
  await userEvent.click(within(dialog).getByRole('button', { name: /분석·지식 보기/ }));

  const detail = await screen.findByRole('dialog', { name: '게임 DW' });
  expect(
    await within(detail).findByRole('tab', { name: '테이블 지도', selected: true }),
  ).toBeInTheDocument();
  await userEvent.click(await within(detail).findByRole('button', { name: /매출내역/ }));
  expect(within(detail).getByText('결제 1건')).toBeInTheDocument();
  expect(within(detail).getByText('base_dt + id')).toBeInTheDocument();
  expect(router.state.location.pathname).toBe('/projects/p1');
});

test('a copied warehouse shows as a copy with its database, and opens without a recapture', async () => {
  const copy = {
    ...source,
    id: 'source-copy',
    kind: 'warehouse_copy',
    name: '데모 복사본',
    config: { import_id: 'i1', glue_database: 'kcopy_demo' },
    capture: { table_count: 3, captured_at: '2026-09-23T00:00:00Z' },
  };
  renderPage([copy], 'owner', [], [], '/projects/p1?open=databases');

  const dialog = await screen.findByRole('dialog', { name: '데이터베이스' });
  expect(await within(dialog).findByText('kcopy_demo · 테이블 3개')).toBeInTheDocument();
  expect(within(dialog).getByText('복사본')).toBeInTheDocument();
  await userEvent.click(within(dialog).getByRole('button', { name: /분석·지식 보기/ }));

  const detail = await screen.findByRole('dialog', { name: '데모 복사본' });
  expect(await within(detail).findByText(/복사본 · .*kcopy_demo · 테이블 3개/)).toBeInTheDocument();
  // A copy is made once: only a connected warehouse is captured again.
  expect(within(detail).queryByRole('button', { name: '테이블 다시 가져오기' })).toBeNull();
});

test("a card's gear opens that source's settings over the list, without opening the source", async () => {
  const settled = {
    status: 'ready',
    created_at: '2026-09-22T00:00:00Z',
    updated_at: '2026-09-23T00:00:00Z',
    created_by: 'sample-owner',
    analysis_budget_bytes: null,
    settings_changed_by: '',
    settings_changed_at: null,
    analysis_budget: {
      bytes: 1024 ** 4,
      is_default: true,
      default_bytes: 1024 ** 4,
      min_bytes: 10 * 1024 ** 3,
      max_bytes: 10 * 1024 ** 4,
    },
  };
  const copy = {
    ...source,
    ...settled,
    id: 'source-copy',
    kind: 'warehouse_copy',
    name: '데모 복사본',
    config: { import_id: 'import-demo', glue_database: 'kcopy_demo' },
  };
  renderPage([{ ...source, ...settled }, copy], 'owner', [], [], '/projects/p1?open=databases');

  const list = await screen.findByRole('dialog', { name: '데이터베이스' });
  expect(await within(list).findByRole('button', { name: '게임 DW 설정' })).toBeInTheDocument();
  const gear = within(list).getByRole('button', { name: '데모 복사본 설정' });
  expect(gear).toHaveAttribute('title', '데모 복사본 설정');
  await userEvent.click(gear);

  const settings = screen.getByRole('dialog', { name: '데모 복사본 설정' });
  expect(within(settings).getByText('import-demo')).toBeInTheDocument();
  expect(within(settings).getByRole('region', { name: '분석 예산' })).toBeInTheDocument();
  // The list stays where it was: no source was opened behind the settings.
  expect(screen.getByRole('dialog', { name: '데이터베이스' })).toBeInTheDocument();
  expect(screen.queryByRole('dialog', { name: '데모 복사본' })).toBeNull();

  await userEvent.click(within(settings).getByRole('button', { name: '닫기' }));
  expect(screen.queryByRole('dialog', { name: '데모 복사본 설정' })).toBeNull();
  expect(within(list).getByRole('button', { name: '데모 복사본 설정' })).toBeInTheDocument();
});

test('the pending count reads the sets waiting for review alone, not the history', async () => {
  const asked: string[] = [];
  const waiting = (id: string) => ({
    id,
    title: id,
    changes: [],
    status: 'pending',
    author: 'vera',
    origin: '',
    created_at: '2026-09-30T00:00:00Z',
    base_version: 3,
  });
  renderPage([source]);
  const shown = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (url, init) => {
    const at = String(url);
    if (at.includes('/knowledge/changes')) {
      asked.push(at);
      // Only the pending endpoint is what the count is of (rel#8).
      return at.endsWith('/knowledge/changes?status=pending')
        ? Response.json({ changes: [waiting('c1'), waiting('c2')], next: null })
        : Response.json({ changes: [waiting('h1')], next: 'h1' });
    }
    return shown(url, init);
  });
  await userEvent.click(await screen.findByRole('button', { name: '지식 검토함' }));
  const inbox = await screen.findByRole('dialog', { name: '지식 검토함' });
  await userEvent.click(within(inbox).getByText('검토 도구'));
  const row = await within(inbox).findByRole('button', { name: /검토 대기 제안/ });
  expect(within(row).getByText('2')).toBeInTheDocument();
  expect(asked.every((a) => a.endsWith('?status=pending'))).toBe(true);
});

test('a question is asked once knowledge is active, and waits for its answer', async () => {
  renderPage([source]);

  const box = await screen.findByLabelText('질문');
  await waitUntil(() => expect(box).toBeEnabled());
  await userEvent.type(box, '7월 매출{Enter}');

  expect(await screen.findByRole('article', { name: '7월 매출' })).toBeInTheDocument();
  expect(await screen.findByRole('status', { name: '생각 중' })).toBeInTheDocument();
});

test('a question shows the moment it is sent, and the desk waits until data is on its way', async () => {
  let release = () => {};
  holdAsk = new Promise((done) => (release = done));
  renderPage([source]);

  const box = await screen.findByLabelText('질문');
  await waitUntil(() => expect(box).toBeEnabled());
  await userEvent.type(box, '7월 매출{Enter}');

  // The API has not answered the send yet: the question is on the screen all the same.
  const card = screen.getByRole('article', { name: '7월 매출' });
  expect(box).toHaveValue('');
  expect(screen.getByRole('status', { name: '생각 중' })).toBeInTheDocument();
  // Only the question is being read: nothing is coming to the desk yet.
  expect(screen.queryByRole('complementary', { name: '결과' })).toBeNull();

  release();
  // Read back from the conversation, it is the same card: its seconds go on counting.
  await waitUntil(() =>
    expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).endsWith('/c1/questions'))).toBe(
      true,
    ),
  );
  await waitUntil(() => expect(screen.getByRole('article', { name: '7월 매출' })).toBe(card));
});

test('without knowledge the question box explains why it is closed', async () => {
  renderPage([]);
  expect(await screen.findByPlaceholderText(/분석이 끝난 뒤/)).toBeDisabled();
});

test('the directory leads to each source kind and back', async () => {
  renderPage([]);

  await userEvent.click(await screen.findByRole('button', { name: '소스 보기' }));
  const dialog = screen.getByRole('dialog', { name: '소스' });
  await userEvent.click(within(dialog).getByRole('button', { name: '문서 보기' }));
  expect(
    await within(screen.getByRole('dialog', { name: '문서' })).findByText(/아직 문서가 없습니다/),
  ).toBeInTheDocument();

  await userEvent.click(screen.getByRole('button', { name: '소스 목록' }));
  expect(screen.getByRole('dialog', { name: '소스' })).toBeInTheDocument();
});

test('an empty database view offers to connect, and connecting opens the form', async () => {
  renderPage([]);

  await userEvent.click(await screen.findByRole('button', { name: '소스 보기' }));
  await userEvent.click(screen.getByRole('button', { name: '데이터베이스 보기' }));
  await userEvent.click(screen.getByRole('button', { name: '연결하기' }));

  expect(screen.getByRole('dialog', { name: '데이터 연결' })).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /CSV 업로드/ })).toBeNull();
});

test('viewers cannot connect', async () => {
  renderPage([], 'viewer');

  await userEvent.click(await screen.findByRole('button', { name: '소스 보기' }));
  await userEvent.click(screen.getByRole('button', { name: '데이터베이스 보기' }));
  expect(screen.queryByRole('button', { name: '연결하기' })).toBeNull();
});

test.each(['owner', 'editor'])(
  '%s opens project settings from the header without losing the conversation or draft',
  async (role) => {
    const user = userEvent.setup();
    const saved = {
      id: 'saved-question',
      conversation_id: 'c1',
      question: '현재 대화의 질문',
      asked_at: '2026-11-01T00:00:00Z',
      status: 'chat',
      error: '',
      answer: { status: 'chat', message: '현재 대화의 답변' },
    };
    const router = renderPage([source], role, [saved], [], '/projects/p1?conversation=c1');
    const draft = await screen.findByLabelText('질문', { exact: true });
    await waitUntil(() => expect(draft).toBeEnabled());
    await user.type(draft, '아직 보내지 않은 질문');
    await screen.findByText('현재 대화의 답변');
    const location = router.state.location;
    const settings = await screen.findByRole('button', { name: '프로젝트 설정' });
    expect(settings).toHaveAttribute('title', '프로젝트 설정');
    expect(settings).toHaveAttribute('aria-haspopup', 'dialog');
    expect(settings.closest('[data-header-control="review"]')).not.toBeNull();

    await user.click(settings);
    const dialog = screen.getByRole('dialog', { name: '프로젝트 설정' });
    const name = within(dialog).getByRole('textbox', { name: /이름/ });
    expect(name).toHaveValue('게임 분석');
    expect(within(dialog).getByRole('group', { name: '지식 언어' })).toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: '저장' })).toBeDisabled();
    await user.clear(name);
    await user.type(name, '저장하지 않을 이름');
    await user.click(within(dialog).getByRole('button', { name: '취소' }));

    expect(screen.queryByRole('dialog', { name: '프로젝트 설정' })).toBeNull();
    expect(draft).toHaveValue('아직 보내지 않은 질문');
    expect(screen.getByText('현재 대화의 답변')).toBeInTheDocument();
    expect(router.state.location).toEqual(location);
    expect(vi.mocked(fetch).mock.calls.filter(([, init]) => init?.method === 'PATCH')).toHaveLength(
      0,
    );
    expect(asks).toHaveLength(0);
  },
);

test('viewers have no project settings action', async () => {
  renderPage([source], 'viewer');
  await screen.findByRole('complementary', { name: '대화' });
  expect(screen.queryByRole('button', { name: '프로젝트 설정' })).toBeNull();
});

test('an analysis in progress shows where it is, without opening anything', async () => {
  renderPage(
    [source],
    'owner',
    [],
    [
      {
        id: 'run-1',
        source_id: 'source-1',
        status: 'running',
        stage: 'interpret',
        table_count: 17,
        profiled_done: 17,
        interpreted_done: 9,
        tables: [],
        relationships: {},
        started_at: new Date().toISOString(),
      },
    ],
  );
  expect(
    await screen.findByRole('button', { name: /분석 중 · 의미 해석 9\/17/ }),
  ).toBeInTheDocument();
});

test('an unknown word is asked back; the answer serves the question, kept only when asked', async () => {
  const clarifying = {
    id: 'q1',
    conversation_id: 'c1',
    question: '하늘별 매출',
    asked_at: new Date().toISOString(),
    status: 'needs_clarification',
    error: '',
    answer: {
      status: 'needs_clarification',
      clarification: {
        term: '하늘별',
        question: "'하늘별'는 어떤 게임인가요?",
        options: [
          { label: '아스트라리 나이트메어', description: '', meaning: 'ASR', refers: [] },
          { label: '아이언윙', description: '', meaning: 'IRON', refers: [] },
        ],
      },
    },
  };
  renderPage([source], 'owner', [clarifying]);

  await screen.findByRole('complementary', { name: '대화' });
  await userEvent.click(
    await screen.findByRole('button', { name: /^(?!.* (?:삭제|더보기)$).*하늘별 매출/ }),
  );
  expect(await screen.findByText("'하늘별'는 어떤 게임인가요?")).toBeInTheDocument();
  await userEvent.click(screen.getAllByRole('radio')[0]);
  const keep = screen.getByRole('checkbox', { name: /"하늘별"의 뜻을 지식에 기억하기/ });
  expect(keep).not.toBeChecked();
  await userEvent.click(keep);
  await userEvent.click(screen.getByRole('button', { name: '답하기' }));
  // The submitted choice stays visible while one shared indicator tracks its continuation.
  expect(screen.queryByRole('button', { name: '답하기' })).toBeNull();
  const selected = (await screen.findByText('선택한 내용')).closest('details')!;
  expect(selected).toBeVisible();
  expect(within(selected).getByText('아스트라리 나이트메어')).toBeVisible();
  expect(screen.getByRole('status', { name: '생각 중' })).toBeVisible();
  await waitUntil(() =>
    expect(replies).toEqual([{ option: 0, remember: true, response_language: 'ko' }]),
  );
});

test('a value the question left open is chosen for that question alone', async () => {
  const choosing = {
    id: 'q2',
    conversation_id: 'c1',
    question: '패치 전후 7일 평균 플레이타임',
    asked_at: new Date().toISOString(),
    status: 'needs_clarification',
    error: '',
    answer: {
      status: 'needs_clarification',
      clarification: {
        kind: 'choice',
        term: '패치',
        question: '어느 패치를 기준으로 비교할까요?',
        options: [{ label: '3.0 (2024-05-15)', description: '', meaning: '', refers: [] }],
      },
    },
  };
  renderPage([source], 'viewer', [choosing]);

  await screen.findByRole('complementary', { name: '대화' });
  await userEvent.click(
    await screen.findByRole('button', { name: /^(?!.* (?:삭제|더보기)$).*패치 전후/ }),
  );
  expect(await screen.findByText('어느 패치를 기준으로 비교할까요?')).toBeInTheDocument();
  expect(screen.getByText('고른 답은 이 질문에만 씁니다.')).toBeInTheDocument();
  expect(screen.queryByRole('checkbox')).toBeNull();
  // A viewer answers their own question too.
  await userEvent.click(screen.getAllByRole('radio')[0]);
  await userEvent.click(screen.getByRole('button', { name: '답하기' }));
  await waitUntil(() =>
    expect(replies).toEqual([{ option: 0, remember: false, response_language: 'ko' }]),
  );
});

test('a window is part of the address: a link opens it, back closes it', async () => {
  const linked = renderPage([], 'owner', [], [], '/projects/p1?open=documents');
  expect(await screen.findByRole('dialog', { name: '문서' })).toBeInTheDocument();
  linked.dispose();
  cleanup();

  const router = renderPage([]);
  await userEvent.click(await screen.findByRole('button', { name: '소스 보기' }));
  expect(router.state.location.search).toBe('?open=directory');
  // Moving inside the window keeps one entry: back closes it.
  await userEvent.click(screen.getByRole('button', { name: '문서 보기' }));
  expect(router.state.location.search).toBe('?open=documents');
  await act(() => router.navigate(-1));
  expect(router.state.location.search).toBe('');
  await waitUntil(() => expect(screen.queryByRole('dialog')).toBeNull());
});

test('a running question alone is read again until it settles, not its whole conversation', async () => {
  const running = {
    id: 'q1',
    question: '지난달 매출',
    conversation_id: 'c1',
    asked_at: new Date().toISOString(),
    status: 'running',
    step: 'query',
    answer: null,
    error: '',
  } as unknown as Question;
  const questions = [running];
  renderPage([source], 'owner', questions);
  const calls = () => vi.mocked(fetch).mock.calls.map(([url]) => String(url));
  const read = (end: string) => calls().filter((url) => url.endsWith(end)).length;
  await screen.findByRole('complementary', { name: '대화' });
  // By its words: the history list is a menu before web-a11y and buttons after it.
  await userEvent.click(await screen.findByText('지난달 매출'));
  await vi.waitUntil(() => read('/questions/q1') > 0, { timeout: 5000 });
  questions[0] = { ...running, status: 'not_answerable', error: '모르는 표입니다.' } as Question;
  expect(
    await screen.findByText(saying('모르는 표입니다.'), {}, { timeout: 5000 }),
  ).toBeInTheDocument();
  // The conversation was read once, as it was opened; settled, the question is read no more.
  expect(read('/conversations/c1/questions')).toBe(1);
  const settled = read('/questions/q1');
  await new Promise((wait) => setTimeout(wait, 2500));
  expect(read('/questions/q1')).toBe(settled);
}, 15_000);

test('the model picked in the composer is sent with each question and kept for this browser', async () => {
  renderPage([source]);
  const box = await screen.findByLabelText('질문');
  await waitUntil(() => expect(box).toBeEnabled());
  await userEvent.click(await screen.findByRole('button', { name: '모델: Claude Sonnet 5.5' }));
  const menu = screen.getByRole('menu', { name: '질문에 쓸 모델' });
  expect(within(menu).getByRole('menuitemradio', { name: /Claude Sonnet 5\.5/ })).toHaveAttribute(
    'aria-checked',
    'true',
  );
  expect(within(menu).getByText('깊이 · 느림')).toBeInTheDocument();
  await userEvent.click(within(menu).getByRole('menuitemradio', { name: /Claude Opus 5\.5/ }));
  expect(screen.queryByRole('menu')).toBeNull();
  expect(screen.getByRole('button', { name: '모델: Claude Opus 5.5' })).toBeInTheDocument();
  expect(localStorage.getItem('knoria-question-model')).toBe(DEEP_MODEL);
  await userEvent.type(box, '7월 매출{Enter}');
  await waitUntil(() =>
    expect(asks).toEqual([
      {
        question: '7월 매출',
        conversation_id: null,
        model_id: DEEP_MODEL,
        response_language: 'ko',
      },
    ]),
  );
});

test('a model the server no longer offers is read as its default', async () => {
  localStorage.setItem('knoria-question-model', 'global.anthropic.claude-gone');
  renderPage([source]);
  expect(
    await screen.findByRole('button', { name: '모델: Claude Sonnet 5.5' }),
  ).toBeInTheDocument();
});

test('the first question waits for model options and uses the remembered choice', async () => {
  let loaded!: () => void;
  holdOptions = new Promise<void>((resolve) => {
    loaded = resolve;
  });
  localStorage.setItem('knoria-question-model', DEEP_MODEL);
  renderPage([source]);
  const box = await screen.findByLabelText('질문');
  expect(box).toBeDisabled();
  expect(asks).toEqual([]);
  await act(async () => loaded());
  await waitUntil(() => expect(box).toBeEnabled());
  await userEvent.type(box, '7월 매출{Enter}');
  await waitUntil(() =>
    expect(asks).toEqual([
      {
        question: '7월 매출',
        conversation_id: null,
        model_id: DEEP_MODEL,
        response_language: 'ko',
      },
    ]),
  );
});

test.each([true, false])(
  'an options failure never chooses the client route (%s), and retry follows the API',
  async (clientFlag) => {
    setAgentChat(undefined, clientFlag);
    optionsFail = true;
    renderPage([source]);
    const box = await screen.findByLabelText('질문');
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Question options unavailable');
    expect(box).toBeDisabled();
    expect(asks).toEqual([]);
    optionsFail = false;
    questionOptions = { ...questionOptions, agent_chat: false };
    await userEvent.click(within(alert).getByRole('button', { name: '다시 시도' }));
    await waitUntil(() => expect(box).toBeEnabled());
    await userEvent.type(box, '7월 매출{Enter}');
    await waitUntil(() => expect(asks).toHaveLength(1));
  },
);

test('while a question runs the send button stops it, and its card says it stopped', async () => {
  questionOptions = { ...questionOptions, stop: true };
  const questions: Question[] = [];
  renderPage([source], 'owner', questions);
  const box = await screen.findByLabelText('질문');
  await waitUntil(() => expect(box).toBeEnabled());
  expect(screen.queryByRole('button', { name: '답 만들기 중지' })).toBeNull();
  await userEvent.type(box, '7월 매출{Enter}');
  const card = await screen.findByRole('article', { name: '7월 매출' });
  await userEvent.click(await screen.findByRole('button', { name: '답 만들기 중지' }));
  await waitUntil(() => expect(cancels).toEqual(['q1']));
  expect(await within(card).findByText('중지됨')).toBeInTheDocument();
  // Over for the person: the next question may be sent, and the stopped one asked again.
  expect(screen.queryByRole('button', { name: '답 만들기 중지' })).toBeNull();
  expect(within(card).getByRole('button', { name: '다시 묻기' })).toBeInTheDocument();
});

test('with stopping off, a running question shows no stop button', async () => {
  renderPage([source], 'owner', []);
  const box = await screen.findByLabelText('질문');
  await waitUntil(() => expect(box).toBeEnabled());
  await userEvent.type(box, '7월 매출{Enter}');
  await screen.findByRole('article', { name: '7월 매출' });
  expect(screen.queryByRole('button', { name: '답 만들기 중지' })).toBeNull();
  expect(screen.getByRole('button', { name: '질문 보내기' })).toBeDisabled();
});

test('an analyzed collection enables document chat without a database or an applied ontology', async () => {
  setAgentChat(undefined, true);
  collectionItems = [
    {
      id: 'c',
      name: 'Guides',
      documents: 100,
      active_import: 'i',
      pending_import: 'i',
      import: { id: 'i', phase: 'review', total: 100, completed: 100, failed: 0 },
    },
  ];
  renderPage([]);
  await waitUntil(() => expect(screen.getByLabelText('질문', { exact: true })).toBeEnabled());
  expect(
    screen.queryByRole('heading', { name: '먼저 데이터를 이어 주세요' }),
  ).not.toBeInTheDocument();
  const sources = screen.getByRole('button', { name: '소스 보기' });
  expect(sources).toHaveTextContent('문서1');
});

test('server document capability enables questions when the global client agent flag is off', async () => {
  setAgentChat(undefined, false);
  questionOptions = { ...questionOptions, agent_chat: true };
  collectionItems = [
    {
      id: 'c',
      name: 'Website',
      documents: 4,
      active_import: 'i',
      pending_import: '',
      import: { id: 'i', phase: 'review', total: 4, completed: 4, failed: 0 },
    },
  ];
  renderPage([]);
  await waitUntil(() => expect(screen.getByLabelText('질문', { exact: true })).toBeEnabled());
  expect(
    screen.queryByRole('heading', { name: '먼저 데이터를 이어 주세요' }),
  ).not.toBeInTheDocument();
});

test('an older pending request keeps its choice with its own prompt after a newer independent question', async () => {
  const old = {
    id: 'older-request',
    conversation_id: 'c1',
    question: 'Earlier device lookup',
    asked_at: '2026-11-01T00:00:00Z',
    status: 'needs_clarification',
    error: '',
    answer: {
      status: 'needs_clarification',
      clarification: {
        kind: 'choice',
        term: 'customer scope',
        question: 'Which scope for the earlier lookup?',
        options: [{ label: 'Earlier company only', description: '', meaning: '', refers: [] }],
      },
    },
  };
  const later = {
    id: 'newer-request',
    conversation_id: 'c1',
    question: 'A different independent question',
    asked_at: '2026-11-01T00:01:00Z',
    status: 'chat',
    error: '',
    answer: { status: 'chat', message: 'Different question answer.' },
  };
  renderPage([source], 'owner', [old, later]);
  await screen.findByRole('complementary', { name: '대화' });
  await userEvent.click(
    await screen.findByRole('button', { name: /^(?!.* (?:삭제|더보기)$).*Earlier device lookup/ }),
  );
  const scope = await screen.findByText('Which scope for the earlier lookup?');
  expect(scope.closest('.agent-exchange')?.querySelector('.qa-question')).toHaveTextContent(
    old.question,
  );
});

test('an older request still waiting for choices does not reveal partial rows when a new request starts', async () => {
  const old = {
    id: 'older-request',
    conversation_id: 'c1',
    question: 'Earlier device lookup',
    asked_at: '2026-11-01T00:00:00Z',
    status: 'chat',
    error: '',
    parts: ['older-choice', 'older-result'],
    answer: { status: 'chat', message: 'Earlier lookup preparation.' },
  };
  const pending = {
    ...old,
    id: 'older-choice',
    question: 'Earlier scope selection',
    status: 'needs_clarification',
    parts: undefined,
    agent_turn_id: old.id,
    answer: {
      status: 'needs_clarification',
      clarification: {
        kind: 'choice',
        term: 'scope',
        question: 'Choose the earlier scope',
        options: [{ label: 'Earlier company only', description: '', meaning: '', refers: [] }],
      },
    },
  };
  const partial = {
    ...old,
    id: 'older-result',
    question: 'Partial earlier record',
    status: 'answered',
    parts: undefined,
    agent_turn_id: old.id,
    answer: {
      question: 'Partial earlier record',
      status: 'answered',
      spec: null,
      sql: 'SELECT id FROM records',
      columns: ['Record'],
      rows: [['partial record token']],
      notes: [],
      message: '',
      clarification: null,
      knowledge_version: 1,
      elapsed_ms: {},
      scanned_bytes: 0,
    },
  };
  const latest = {
    id: 'newer-request',
    conversation_id: 'c1',
    question: 'A different independent question',
    asked_at: '2026-11-01T00:01:00Z',
    status: 'chat',
    error: '',
    answer: { status: 'chat', message: 'Different question answer.' },
  };
  renderPage([source], 'owner', [old, pending, partial, latest]);
  await screen.findByRole('complementary', { name: '대화' });
  await userEvent.click(
    await screen.findByRole('button', { name: /^(?!.* (?:삭제|더보기)$).*Earlier device lookup/ }),
  );
  await screen.findByText('Choose the earlier scope');
  expect(screen.queryByText('partial record token')).toBeNull();
});

test('saved choices remain beside their completed request after a newer independent question', async () => {
  const original = {
    id: 'older-choice',
    conversation_id: 'c1',
    question: 'Earlier choice request',
    asked_at: '2026-11-01T00:00:00Z',
    status: 'clarified',
    error: '',
    answer: {
      status: 'needs_clarification',
      clarification: {
        kind: 'choice',
        term: 'scope',
        question: 'Which earlier customer scope?',
        options: [
          { label: 'Our company only', description: '', meaning: '', refers: [] },
          { label: 'All selected customers', description: '', meaning: '', refers: [] },
        ],
      },
    },
  };
  const receipt = {
    id: 'older-receipt',
    conversation_id: 'c1',
    question: original.question,
    asked_at: '2026-11-01T00:01:00Z',
    status: 'chat',
    error: '',
    term_answer: { question_id: original.id, option: 1, text: null },
    answer: { status: 'chat', message: 'Earlier request complete.' },
  };
  const newer = {
    id: 'newer-request',
    conversation_id: 'c1',
    question: 'New unrelated question',
    asked_at: '2026-11-01T00:02:00Z',
    status: 'chat',
    error: '',
    answer: { status: 'chat', message: 'New independent answer.' },
  };
  renderPage([source], 'owner', [original, receipt, newer]);
  await screen.findByRole('complementary', { name: '대화' });
  await userEvent.click(
    await screen.findByRole('button', { name: /^(?!.* (?:삭제|더보기)$).*Earlier choice request/ }),
  );
  const chosen = await screen.findByText('All selected customers');
  expect(chosen.closest('.request-selection-summary')).toBeVisible();
  expect(chosen.closest('.agent-exchange')?.querySelector('.qa-question')).toHaveTextContent(
    original.question,
  );
});

test('an unsent older choice draft keeps its DOM, outside the submitted summary, while a newer request finishes', async () => {
  const original = {
    id: 'older-choice',
    conversation_id: 'c1',
    question: 'Earlier draft request',
    asked_at: '2026-11-01T00:00:00Z',
    status: 'needs_clarification',
    error: '',
    answer: {
      status: 'needs_clarification',
      clarification: {
        kind: 'choice',
        term: 'scope',
        question: 'Which earlier customer scope?',
        options: [{ label: 'Keep this earlier choice', description: '', meaning: '', refers: [] }],
      },
    },
  };
  const questions: Question[] = [original];
  renderPage([source], 'owner', questions);
  await screen.findByRole('complementary', { name: '대화' });
  await userEvent.click(
    await screen.findByRole('button', { name: /^(?!.* (?:삭제|더보기)$).*Earlier draft request/ }),
  );
  const radio = await screen.findByRole('radio', { name: /Keep this earlier choice/ });
  await userEvent.click(radio);
  const oldHost = radio.closest('.conversation-choices');
  const box = screen.getByLabelText('질문', { exact: true });
  await userEvent.type(box, 'A newer independent request{Enter}');
  await waitUntil(() => expect(asks).toHaveLength(1));
  const at = questions.findIndex((question) => question.id === 'q1');
  questions[at] = {
    ...questions[at],
    status: 'chat',
    answer: { status: 'chat', message: 'The newer request is complete.' },
  };
  await screen.findByText(saying('The newer request is complete.'));
  const restored = await screen.findByRole('radio', { name: /Keep this earlier choice/ });
  expect(restored).toBe(radio);
  expect(restored.closest('.conversation-choices')).toBe(oldHost);
  expect(restored).toHaveAttribute('aria-checked', 'true');
  // The selection summary lists submitted choices only; an unsent draft stays in its card.
  const summary = restored.closest('.agent-exchange')?.querySelector('.request-selection-summary');
  expect(summary?.textContent ?? '').not.toContain('Keep this earlier choice');
  expect(replies).toEqual([]);
});

test('returning to a conversation restores the unsent choice in its card, not in the submitted summary', async () => {
  const original = {
    id: 'draft-choice',
    conversation_id: 'c1',
    question: 'A draft choice to revisit',
    asked_at: '2026-11-01T00:00:00Z',
    status: 'needs_clarification',
    error: '',
    answer: {
      status: 'needs_clarification',
      clarification: {
        kind: 'choice',
        term: 'scope',
        question: 'Which customer scope?',
        options: [
          { label: 'Remembered first choice', description: '', meaning: '', refers: [] },
          { label: 'Another choice', description: '', meaning: '', refers: [] },
        ],
      },
    },
  };
  const router = renderPage([source], 'owner', [original], [], '/projects/p1?conversation=c1');
  const held = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (url, init) =>
    String(url).endsWith('/conversations/c2/questions')
      ? Response.json({ questions: [] })
      : held(url, init),
  );
  await userEvent.click(await screen.findByRole('radio', { name: /Remembered first choice/ }));
  await act(() => router.navigate('/projects/p1?conversation=c2'));
  await waitUntil(() =>
    expect(screen.queryByRole('radio', { name: /Remembered first choice/ })).toBeNull(),
  );
  await act(() => router.navigate('/projects/p1?conversation=c1'));
  const restored = await screen.findByRole('radio', { name: /Remembered first choice/ });
  expect(
    restored.closest('.agent-exchange')?.querySelector('.request-selection-summary')?.textContent ??
      '',
  ).not.toContain('Remembered first choice');
  expect(restored).toHaveAttribute('aria-checked', 'true');
  expect(replies).toEqual([]);
});

const refreshChoice = () => ({
  id: 'refresh-choice',
  conversation_id: 'c1',
  question: 'Keep the current choice visible',
  asked_at: '2026-11-01T00:00:00Z',
  status: 'needs_clarification',
  error: '',
  answer: {
    status: 'needs_clarification',
    clarification: {
      kind: 'choice',
      term: 'scope',
      question: 'Which scope should survive a refresh?',
      options: [{ label: 'Keep this selected scope', description: '', meaning: '', refers: [] }],
    },
  },
});

test.each([408, 429, 500, 502, 503, 504, new TypeError('Network request timed out')])(
  'a transient background read failure preserves the same choice DOM and draft: %s',
  async (failure) => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    renderPage([source], 'owner', [refreshChoice()], [], '/projects/p1?conversation=c1', client);
    const radio = await screen.findByRole('radio', { name: /Keep this selected scope/ });
    await userEvent.click(radio);
    const host = radio.closest('.conversation-choices');
    conversationReadFailure = failure;
    await act(() =>
      client.invalidateQueries({ queryKey: keys.conversation('p1', 'c1'), exact: true }),
    );
    await waitUntil(() =>
      expect(client.getQueryState(keys.conversation('p1', 'c1'))?.status).toBe('error'),
    );
    await screen.findByText(
      '최신 대화를 불러오지 못했습니다. 마지막으로 확인한 내용을 표시합니다.',
    );
    expect(radio).toBeInTheDocument();
    expect(radio.closest('.conversation-choices')).toBe(host);
    expect(radio).toHaveAttribute('aria-checked', 'true');
    conversationReadFailure = null;
    await userEvent.click(screen.getByRole('button', { name: '다시 불러오기' }));
    await waitUntil(() =>
      expect(
        screen.queryByText('최신 대화를 불러오지 못했습니다. 마지막으로 확인한 내용을 표시합니다.'),
      ).toBeNull(),
    );
    expect(radio).toBeInTheDocument();
    expect(radio).toHaveAttribute('aria-checked', 'true');
  },
);

test.each([401, 403, 404])(
  'an authoritative conversation denial hides the open result desk too: %s',
  async (failure) => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const saved = {
      id: 'private-result',
      conversation_id: 'c1',
      question: 'Saved private result',
      asked_at: '2026-11-01T00:00:00Z',
      status: 'answered',
      error: '',
      answer: {
        question: 'Saved private result',
        status: 'answered',
        spec: null,
        sql: 'SELECT id FROM records',
        columns: ['Record'],
        rows: [['PRIVATE-BEFORE']],
        notes: [],
        message: '',
        clarification: null,
        knowledge_version: 3,
        elapsed_ms: {},
        scanned_bytes: 0,
      },
    };
    renderPage([source], 'owner', [saved], [], '/projects/p1?conversation=c1', client);
    await userEvent.click(await screen.findByRole('button', { name: '자세히 보기' }));
    expect(screen.getAllByText('PRIVATE-BEFORE').length).toBeGreaterThan(0);
    conversationReadFailure = failure;
    await act(() =>
      client.invalidateQueries({ queryKey: keys.conversation('p1', 'c1'), exact: true }),
    );
    await waitUntil(() => expect(screen.queryAllByText('PRIVATE-BEFORE')).toHaveLength(0));
    expect(screen.getByLabelText('질문', { exact: true })).toBeDisabled();
    conversationReadFailure = 504;
    await act(() =>
      client.invalidateQueries({ queryKey: keys.conversation('p1', 'c1'), exact: true }),
    );
    await waitUntil(() =>
      expect(client.getQueryState(keys.conversation('p1', 'c1'))?.status).toBe('error'),
    );
    expect(screen.queryAllByText('PRIVATE-BEFORE')).toHaveLength(0);
    conversationReadFailure = null;
    saved.answer.rows = [['AUTHORIZED-AGAIN']];
    await userEvent.click(screen.getByRole('button', { name: '다시 시도' }));
    await screen.findAllByText('AUTHORIZED-AGAIN');
    expect(screen.queryAllByText('PRIVATE-BEFORE')).toHaveLength(0);
  },
);

test('an initial list failure without cached content keeps the full load error', async () => {
  conversationReadFailure = 504;
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  renderPage([source], 'owner', [refreshChoice()], [], '/projects/p1?conversation=c1', client);
  expect(await screen.findByRole('alert')).toHaveTextContent('Conversation unavailable');
  expect(screen.queryByRole('radio')).toBeNull();
  expect(
    screen.queryByText('최신 대화를 불러오지 못했습니다. 마지막으로 확인한 내용을 표시합니다.'),
  ).toBeNull();
});

test('a denied conversation drops cached titles and closes an open delete confirmation', async () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const question = { ...refreshChoice(), question: 'PRIVATE-METADATA-TITLE' };
  renderPage([source], 'owner', [question], [], '/projects/p1?conversation=c1', client);
  await screen.findByRole('button', { name: /^PRIVATE-METADATA-TITLE(?! 삭제| 더보기)/ });
  await userEvent.click(
    await screen.findByRole('button', { name: 'PRIVATE-METADATA-TITLE 더보기' }),
  );
  await userEvent.click(
    await screen.findByRole('menuitem', { name: 'PRIVATE-METADATA-TITLE 삭제' }),
  );
  expect(await screen.findByRole('dialog', { name: '대화 삭제' })).toHaveTextContent(
    'PRIVATE-METADATA-TITLE',
  );
  conversationReadFailure = 403;
  await act(() =>
    client.invalidateQueries({ queryKey: keys.conversation('p1', 'c1'), exact: true }),
  );
  await waitUntil(() => expect(screen.queryByRole('dialog', { name: '대화 삭제' })).toBeNull());
  expect(screen.queryByRole('dialog', { name: '대화' })).toBeNull();
  expect(screen.queryByText(/PRIVATE-METADATA-TITLE/)).toBeNull();
  expect(client.getQueryData(keys.conversations('p1'))).toEqual({ conversations: [] });
  conversationReadFailure = null;
  question.question = 'AUTHORIZED-METADATA-TITLE';
  await userEvent.click(screen.getByRole('button', { name: '다시 시도' }));
  await screen.findByRole('button', { name: /^AUTHORIZED-METADATA-TITLE(?! 삭제| 더보기)/ });
  expect(screen.queryByText(/PRIVATE-METADATA-TITLE/)).toBeNull();
});
