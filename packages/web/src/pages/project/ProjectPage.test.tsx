import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { afterEach, vi } from 'vitest';
import { useState } from 'react';
import { HeaderCenterContext, HeaderSlotContext } from '../../app/HeaderSlot';
import { ProjectPage } from './ProjectPage';

const project = { id: 'p1', name: '게임 분석', description: '', role: 'owner' };
const source = {
  id: 'source-1',
  project_id: 'p1',
  name: '게임 DW',
  config: { databases: ['dw', 'meta'] },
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
};

/** The page with the top bar's slot around it, as the app shell gives it. */
function WithHeader() {
  const [slot, setSlot] = useState<HTMLElement | null>(null);
  const [center, setCenter] = useState<HTMLElement | null>(null);
  return (
    <HeaderCenterContext.Provider value={center}>
      <HeaderSlotContext.Provider value={slot}>
        <div ref={setCenter} />
        <div ref={setSlot} />
        <ProjectPage />
      </HeaderSlotContext.Provider>
    </HeaderCenterContext.Provider>
  );
}

function renderPage(
  sources: unknown[],
  role = 'owner',
  questions: Question[] = [],
  analyses: unknown[] = [],
) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      if (url.endsWith('/sources')) return Response.json({ sources });
      if (url.endsWith('/documents')) return Response.json({ documents: [] });
      if (url.endsWith('/sources/source-1'))
        return Response.json({ ...source, kind: 'athena_glue' });
      if (url.endsWith('/knowledge')) {
        return sources.length
          ? Response.json({
              version: { version: 3, applied: 'automatic', created_at: '2026-09-24T00:00:00Z' },
              snapshot,
            })
          : Response.json({ detail: '아직 반영된 지식이 없습니다.' }, { status: 404 });
      }
      if (url.endsWith('/reply')) {
        replies.push(JSON.parse(String(init?.body)));
        return Response.json({ ...questions[0], id: 'q2', status: 'running' }, { status: 202 });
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
      if (url.endsWith('/conversations/c1/questions')) return Response.json({ questions });
      if (url.endsWith('/questions') && init?.method === 'POST') {
        const asked = JSON.parse(String(init.body)).question;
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
    initialEntries: ['/projects/p1'],
  });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return router;
}

const replies: unknown[] = [];

afterEach(() => {
  vi.unstubAllGlobals();
  replies.length = 0;
});

test('a source card opens a popover, and from it the source on its own', async () => {
  const router = renderPage([source]);

  await userEvent.click(await screen.findByRole('button', { name: /데이터베이스 게임 DW/ }));
  const popover = screen.getByRole('dialog', { name: '게임 DW' });
  expect(within(popover).getByText('테이블')).toBeInTheDocument();
  await userEvent.click(within(popover).getByRole('button', { name: '펼쳐 보기' }));

  const detail = await screen.findByRole('dialog', { name: '게임 DW' });
  expect(
    await within(detail).findByRole('tab', { name: '테이블 지도', selected: true }),
  ).toBeInTheDocument();
  await userEvent.click(await within(detail).findByRole('button', { name: /매출내역/ }));
  expect(within(detail).getByText('결제 1건')).toBeInTheDocument();
  expect(within(detail).getByText('base_dt + id')).toBeInTheDocument();
  expect(router.state.location.search).toBe('?view=source&id=source-1');
});

test('a question is asked once knowledge is active, and waits for its answer', async () => {
  renderPage([source]);

  const box = await screen.findByLabelText('질문');
  await vi.waitFor(() => expect(box).toBeEnabled());
  await userEvent.type(box, '7월 매출{Enter}');

  expect(await screen.findByRole('article', { name: '7월 매출' })).toBeInTheDocument();
  expect(await screen.findByText(/질문을 해석하는 중/)).toBeInTheDocument();
});

test('without knowledge the question box explains why it is closed', async () => {
  renderPage([]);
  expect(await screen.findByPlaceholderText(/분석이 끝난 뒤/)).toBeDisabled();
});

test('the views open over the overview, and the path leads back', async () => {
  renderPage([]);

  const views = await screen.findByRole('navigation', { name: '보기' });
  await userEvent.click(within(views).getByRole('button', { name: '문서' }));
  const documents = await screen.findByRole('dialog', { name: '문서' });
  expect(await within(documents).findByText(/아직 올린 문서가 없습니다/)).toBeInTheDocument();

  await userEvent.click(within(documents).getByRole('button', { name: '개요' }));
  expect(screen.queryByRole('dialog', { name: '문서' })).toBeNull();
});

test('with no database the overview offers to connect, and connecting opens the form', async () => {
  renderPage([]);

  await userEvent.click(await screen.findByRole('button', { name: '연결하기' }));
  expect(screen.getByRole('dialog', { name: '데이터베이스 연결' })).toBeInTheDocument();
});

test('viewers cannot connect', async () => {
  renderPage([], 'viewer');

  expect(await screen.findByText(/편집 권한이 있는 사람/)).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: '연결하기' })).toBeNull();
  expect(screen.getByRole('button', { name: '데이터베이스 연결' })).toBeDisabled();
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
    await screen.findByRole('button', { name: /게임 DW · 분석 중 · 의미 해석 9\/17/ }),
  ).toBeInTheDocument();
});

test('an unknown word is asked back, and the chosen meaning is sent to be learned', async () => {
  const clarifying = {
    id: 'q1',
    conversation_id: 'c1',
    question: 'term_01 매출',
    asked_at: new Date().toISOString(),
    status: 'needs_clarification',
    error: '',
    answer: {
      status: 'needs_clarification',
      clarification: {
        term: 'term_01',
        question: "'term_01'는 어떤 게임인가요?",
        options: [
          { label: 'game_01_ko 나이트메어', description: '', meaning: 'game_02', refers: [] },
          { label: 'game_04_ko', description: '', meaning: 'LORD', refers: [] },
        ],
      },
    },
  };
  renderPage([source], 'owner', [clarifying]);

  // The latest conversations are on the overview; one opens where it was left.
  await userEvent.click(await screen.findByRole('button', { name: /term_01 매출/ }));
  expect(await screen.findByText("'term_01'는 어떤 게임인가요?")).toBeInTheDocument();
  await userEvent.click(screen.getAllByRole('radio')[0]);
  await userEvent.click(screen.getByRole('button', { name: '지식에 더하고 다시 묻기' }));
  await vi.waitFor(() => expect(replies).toEqual([{ option: 0 }]));
});
