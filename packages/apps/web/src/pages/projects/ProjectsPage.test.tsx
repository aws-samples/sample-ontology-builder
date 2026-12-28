import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { afterEach, vi } from 'vitest';
import { SessionContext } from '../../app/auth';
import { ProjectsPage } from './ProjectsPage';
import { waitUntil } from '../../test-wait';

const project = (id: string, name: string, updated_at: string) => ({
  id,
  name,
  description: '',
  created_at: updated_at,
  updated_at,
  role: 'owner' as const,
});

function renderPage(name = '') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createMemoryRouter([{ path: '/', element: <ProjectsPage /> }]);
  render(
    <SessionContext.Provider value={{ name }}>
      <QueryClientProvider client={client}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </SessionContext.Provider>,
  );
}

function respond(body: unknown, status = 200) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => new Response(JSON.stringify(body), { status })),
  );
}

afterEach(() => vi.unstubAllGlobals());

test('lists projects newest first and filters by search', async () => {
  respond({
    projects: [
      project('project-a', '알파', '2026-09-01T00:00:00Z'),
      project('project-b', '베타', '2026-09-20T00:00:00Z'),
    ],
  });
  renderPage();

  const names = await screen.findAllByRole('heading', { level: 3 });
  expect(names.map((n) => n.textContent)).toEqual(['베타', '알파']);
  // A card cuts a long name: the pointer reads it whole.
  expect(names[0]).toHaveAttribute('title', '베타');

  await userEvent.type(screen.getByLabelText('프로젝트 검색'), '알');
  expect(screen.getAllByRole('heading', { level: 3 }).map((n) => n.textContent)).toEqual(['알파']);
});

test('shows a retryable error when the API fails', async () => {
  respond({ detail: '서버 오류' }, 500);
  renderPage();

  const alert = await screen.findByRole('alert');
  // What failed first, then what the server said about it.
  expect(alert).toHaveTextContent(/^프로젝트 목록을 불러오지 못했습니다서버 오류/);
  expect(screen.getByRole('button', { name: '다시 시도' })).toBeInTheDocument();
});

test('with no projects the welcome screen replaces the list and greets the user', async () => {
  respond({ projects: [] });
  renderPage('yunwoong');

  const greeting = await screen.findByText('yunwoong님, 환영합니다');
  // What can be connected today: nothing it cannot take yet.
  expect(greeting.closest('section')).toHaveTextContent('데이터베이스, CSV, 문서를 연결하면');
  expect(greeting.closest('section')).not.toHaveTextContent('API');
  expect(screen.getByRole('heading', { name: '첫 프로젝트를 만들어 볼까요?' })).toBeInTheDocument();
  expect(screen.queryByRole('heading', { name: /모든 프로젝트/ })).toBeNull();

  await userEvent.click(screen.getByRole('button', { name: '첫 프로젝트 만들기' }));
  expect(screen.getByRole('dialog', { name: '새 프로젝트' })).toBeInTheDocument();
});

test('a search with no matches keeps the list layout', async () => {
  respond({ projects: [project('project-a', '알파', '2026-09-01T00:00:00Z')] });
  renderPage();

  await userEvent.type(await screen.findByLabelText('프로젝트 검색'), '없는이름');
  expect(screen.getByText('일치하는 프로젝트가 없습니다')).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: /모든 프로젝트/ })).toBeInTheDocument();
});

test('a new project says what it is for, and opens once made', async () => {
  const created = project('project-new', '게임 매출', '2026-09-25T00:00:00Z');
  vi.stubGlobal(
    'fetch',
    vi.fn(async (_url: string, init?: RequestInit) =>
      init?.method === 'POST'
        ? new Response(JSON.stringify(created), { status: 201 })
        : new Response(JSON.stringify({ projects: [] })),
    ),
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createMemoryRouter([
    { path: '/', element: <ProjectsPage /> },
    { path: '/projects/:projectId', element: <p>opened</p> },
  ]);
  render(
    <SessionContext.Provider value={{ name: '' }}>
      <QueryClientProvider client={client}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </SessionContext.Provider>,
  );
  await userEvent.click(await screen.findByRole('button', { name: '첫 프로젝트 만들기' }));
  const dialog = screen.getByRole('dialog', { name: '새 프로젝트' });
  expect(within(dialog).getByText(/프로젝트는 하나의 업무 영역입니다/)).toBeInTheDocument();
  expect(within(dialog).getByText('데이터 연결')).toBeInTheDocument();
  await userEvent.type(within(dialog).getByLabelText(/이름/), '게임 매출');
  expect(within(dialog).getByText('5/80')).toBeInTheDocument();
  await userEvent.click(within(dialog).getByRole('button', { name: '만들기' }));
  expect(await screen.findByText('opened')).toBeInTheDocument();
  expect(router.state.location.pathname).toBe('/projects/project-new');
});

test('an owner renames a project and deletes one only after typing its name', async () => {
  let projects = [project('project-a', '알파', '2026-09-01T00:00:00Z')];
  const calls: { method: string; body: unknown }[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (_url: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET';
      if (method !== 'GET') calls.push({ method, body: JSON.parse(String(init?.body)) });
      if (method === 'PATCH') {
        projects = [{ ...projects[0], name: '알파 분석', description: '게임 DW' }];
        return Response.json(projects[0]);
      }
      if (method === 'DELETE') {
        projects = [];
        return Response.json({ id: 'project-a', status: 'deleting' }, { status: 202 });
      }
      return Response.json({ projects });
    }),
  );
  renderPage();
  await screen.findByRole('heading', { name: '알파' });

  await userEvent.click(screen.getByRole('button', { name: '알파 수정' }));
  const edit = screen.getByRole('dialog', { name: '프로젝트 수정' });
  const [name, description] = within(edit).getAllByRole('textbox');
  await userEvent.clear(name);
  await userEvent.type(name, '알파 분석');
  await userEvent.type(description, '게임 DW');
  await userEvent.click(within(edit).getByRole('button', { name: '저장' }));
  expect(await screen.findByRole('heading', { name: '알파 분석' })).toBeInTheDocument();
  expect(calls[0]).toEqual({
    method: 'PATCH',
    body: { name: '알파 분석', description: '게임 DW' },
  });

  await userEvent.click(screen.getByRole('button', { name: '알파 분석 삭제' }));
  const remove = screen.getByRole('dialog', { name: '프로젝트 삭제' });
  const confirm = within(remove).getByRole('button', { name: '영구 삭제' });
  expect(confirm).toBeDisabled();
  await userEvent.type(within(remove).getByRole('textbox'), '알파 분석');
  await userEvent.click(confirm);
  await waitUntil(() => expect(screen.queryByRole('heading', { name: '알파 분석' })).toBeNull());
  expect(calls[1]).toEqual({ method: 'DELETE', body: { confirm: '알파 분석' } });
});

test('a card says how long ago it changed and what the reader may do there', async () => {
  respond({
    projects: [
      { ...project('project-a', '알파', new Date(Date.now() - 3 * 86_400_000).toISOString()) },
      {
        ...project('project-b', '베타', new Date(Date.now() - 4 * 86_400_000).toISOString()),
        role: 'viewer',
      },
    ],
  });
  renderPage();

  const alpha = (await screen.findByRole('link', { name: '알파 프로젝트 열기' })).closest(
    'article',
  )!;
  expect(within(alpha).getByText('3일 전 업데이트')).toBeInTheDocument();
  expect(within(alpha).getByText('소유자')).toBeInTheDocument();
  expect(within(alpha).getByRole('button', { name: '알파 삭제' })).toBeInTheDocument();
  const beta = screen.getByRole('link', { name: '베타 프로젝트 열기' }).closest('article')!;
  expect(within(beta).getByText('보기 전용')).toBeInTheDocument();
  expect(within(beta).queryByRole('button', { name: '베타 수정' })).toBeNull();
});

test('while the list is read, the wait is said as a status', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(() => new Promise(() => {})),
  );
  renderPage();
  expect(screen.getByRole('status')).toHaveTextContent('프로젝트를 불러오는 중');
});

test('a new project is in every language unless one is chosen', async () => {
  const bodies: unknown[] = [];
  const created = project('project-new', '게임 매출', '2026-09-25T00:00:00Z');
  vi.stubGlobal(
    'fetch',
    vi.fn(async (_url: string, init?: RequestInit) => {
      if (init?.method !== 'POST') return new Response(JSON.stringify({ projects: [] }));
      bodies.push(JSON.parse(String(init.body)));
      return new Response(JSON.stringify(created), { status: 201 });
    }),
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createMemoryRouter([
    { path: '/', element: <ProjectsPage /> },
    { path: '/projects/:projectId', element: <p>opened</p> },
  ]);
  render(
    <SessionContext.Provider value={{ name: '' }}>
      <QueryClientProvider client={client}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </SessionContext.Provider>,
  );
  await userEvent.click(await screen.findByRole('button', { name: '첫 프로젝트 만들기' }));
  const dialog = screen.getByRole('dialog', { name: '새 프로젝트' });
  const languages = within(dialog).getByRole('group', { name: '지식 언어' });
  expect(within(languages).getByRole('checkbox', { name: /전부/ })).toBeChecked();
  await userEvent.click(within(languages).getByRole('checkbox', { name: '한국어' }));
  await userEvent.click(within(languages).getByRole('checkbox', { name: '일본어' }));
  await userEvent.type(within(dialog).getByLabelText(/이름/), '게임 매출');
  await userEvent.click(within(dialog).getByRole('button', { name: '만들기' }));
  expect(await screen.findByText('opened')).toBeInTheDocument();
  expect(bodies).toEqual([{ name: '게임 매출', description: '', knowledge_languages: ['en'] }]);
});

test('only the owner turns audio and video transcription off, and it is sent only when changed', async () => {
  const bodies: unknown[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (_url: string, init?: RequestInit) => {
      if (init?.method === 'PATCH') {
        bodies.push(JSON.parse(String(init.body)));
        return Response.json({ ...project('project-a', '알파', '2026-09-01T00:00:00Z') });
      }
      return Response.json({
        projects: [
          { ...project('project-a', '알파', '2026-09-01T00:00:00Z'), transcribe_media: true },
          {
            ...project('project-b', '베타', '2026-09-02T00:00:00Z'),
            role: 'editor',
            transcribe_media: true,
          },
        ],
      });
    }),
  );
  renderPage();
  await userEvent.click(await screen.findByRole('button', { name: '베타 수정' }));
  let edit = screen.getByRole('dialog', { name: '프로젝트 수정' });
  const theirs = within(edit).getByRole('checkbox', { name: '음성·영상 받아쓰기' });
  expect(theirs).toBeChecked();
  expect(theirs).toBeDisabled();
  expect(within(edit).getByText('프로젝트 소유자만 바꿀 수 있습니다.')).toBeInTheDocument();
  await userEvent.click(within(edit).getByRole('button', { name: '취소' }));

  await userEvent.click(screen.getByRole('button', { name: '알파 수정' }));
  edit = screen.getByRole('dialog', { name: '프로젝트 수정' });
  const save = within(edit).getByRole('button', { name: '저장' });
  expect(save).toBeDisabled();
  await userEvent.click(within(edit).getByRole('checkbox', { name: '음성·영상 받아쓰기' }));
  expect(save).toBeEnabled();
  await userEvent.click(save);
  await waitUntil(() =>
    expect(bodies).toEqual([{ name: '알파', description: '', transcribe_media: false }]),
  );
});
