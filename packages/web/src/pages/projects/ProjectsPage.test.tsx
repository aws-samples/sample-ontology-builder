import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { afterEach, vi } from 'vitest';
import { SessionContext } from '../../app/auth';
import { ProjectsPage } from './ProjectsPage';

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

  await userEvent.type(screen.getByLabelText('프로젝트 검색'), '알');
  expect(screen.getAllByRole('heading', { level: 3 }).map((n) => n.textContent)).toEqual(['알파']);
});

test('shows a retryable error when the API fails', async () => {
  respond({ detail: '서버 오류' }, 500);
  renderPage();

  expect(await screen.findByRole('alert')).toHaveTextContent('서버 오류');
  expect(screen.getByRole('button', { name: '다시 시도' })).toBeInTheDocument();
});

test('with no projects the welcome screen replaces the list and greets the user', async () => {
  respond({ projects: [] });
  renderPage('yunwoong');

  expect(await screen.findByText('yunwoong님, 환영합니다')).toBeInTheDocument();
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
