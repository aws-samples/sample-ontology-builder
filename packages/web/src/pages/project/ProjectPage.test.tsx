import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { afterEach, vi } from 'vitest';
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
  question: string;
  asked_at: string;
  status: string;
  answer: unknown;
  error: string;
};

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
      if (url.endsWith('/questions') && init?.method === 'POST') {
        const asked = JSON.parse(String(init.body)).question;
        questions.unshift({
          id: 'q1',
          question: asked,
          asked_at: new Date().toISOString(),
          status: 'running',
          answer: null,
          error: '',
        });
        return Response.json(questions[0], { status: 202 });
      }
      if (url.endsWith('/questions')) return Response.json({ questions });
      if (url.includes('/analyses')) return Response.json({ analyses });
      return Response.json({ ...project, role });
    }),
  );
  const router = createMemoryRouter([{ path: '/projects/:projectId', element: <ProjectPage /> }], {
    initialEntries: ['/projects/p1'],
  });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return router;
}

afterEach(() => vi.unstubAllGlobals());

test('a source opens inside the sources window, on what its analysis learned', async () => {
  const router = renderPage([source]);

  const row = await screen.findByRole('button', { name: '데이터베이스 보기' });
  expect(await within(row).findByText('1')).toBeInTheDocument();
  await userEvent.click(row);

  const dialog = screen.getByRole('dialog', { name: '데이터베이스' });
  expect(within(dialog).getByText('dw · meta · 테이블 17개')).toBeInTheDocument();
  await userEvent.click(within(dialog).getByRole('button', { name: /분석·지식 보기/ }));

  const detail = await screen.findByRole('dialog', { name: '게임 DW' });
  expect(
    await within(detail).findByRole('tab', { name: '지식 지도', selected: true }),
  ).toBeInTheDocument();
  await userEvent.click(await within(detail).findByRole('button', { name: /매출내역/ }));
  expect(within(detail).getByText('결제 1건')).toBeInTheDocument();
  expect(within(detail).getByText('base_dt + id')).toBeInTheDocument();
  expect(router.state.location.pathname).toBe('/projects/p1');
});

test('a question is asked once knowledge is active, and waits for its answer', async () => {
  renderPage([source]);

  const box = await screen.findByLabelText('질문');
  await vi.waitFor(() => expect(box).toBeEnabled());
  await userEvent.type(box, '7월 매출{Enter}');

  expect(await screen.findByText('7월 매출')).toBeInTheDocument();
  expect(await screen.findByText(/질문을 해석하는 중/)).toBeInTheDocument();
});

test('without knowledge the question box explains why it is closed', async () => {
  renderPage([]);
  expect(await screen.findByPlaceholderText(/분석이 끝난 뒤/)).toBeDisabled();
});

test('the directory leads to each source kind and back', async () => {
  renderPage([]);

  await userEvent.click(await screen.findByRole('button', { name: '소스 살펴보기' }));
  const dialog = screen.getByRole('dialog', { name: '소스' });
  await userEvent.click(within(dialog).getByRole('button', { name: '문서 보기' }));
  expect(screen.getByRole('dialog', { name: '문서' })).toHaveTextContent('다음 단계에서 제공');

  await userEvent.click(screen.getByRole('button', { name: '소스 목록' }));
  expect(screen.getByRole('dialog', { name: '소스' })).toBeInTheDocument();
});

test('an empty database view offers to connect, and connecting opens the form', async () => {
  renderPage([]);

  await userEvent.click(await screen.findByRole('button', { name: '데이터베이스 보기' }));
  await userEvent.click(screen.getByRole('button', { name: '연결하기' }));

  expect(screen.getByRole('dialog', { name: '데이터베이스 연결' })).toBeInTheDocument();
});

test('viewers cannot connect', async () => {
  renderPage([], 'viewer');

  await userEvent.click(await screen.findByRole('button', { name: '데이터베이스 보기' }));
  expect(screen.queryByRole('button', { name: '연결하기' })).toBeNull();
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
