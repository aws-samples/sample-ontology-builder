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

function renderPage(sources: unknown[], role = 'owner') {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) =>
      Response.json(url.endsWith('/sources') ? { sources } : { ...project, role }),
    ),
  );
  const router = createMemoryRouter(
    [
      { path: '/projects/:projectId', element: <ProjectPage /> },
      { path: '/projects/:projectId/sources/:sourceId', element: <p>tables</p> },
    ],
    { initialEntries: ['/projects/p1'] },
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return router;
}

afterEach(() => vi.unstubAllGlobals());

test('the sources panel counts databases and opens the database view directly', async () => {
  const router = renderPage([source]);

  const row = await screen.findByRole('button', { name: '데이터베이스 보기' });
  expect(await within(row).findByText('1')).toBeInTheDocument();
  await userEvent.click(row);

  const dialog = screen.getByRole('dialog', { name: '데이터베이스' });
  expect(within(dialog).getByText('dw · meta · 테이블 17개')).toBeInTheDocument();
  await userEvent.click(within(dialog).getByRole('link', { name: /테이블 보기/ }));
  expect(router.state.location.pathname).toBe('/projects/p1/sources/source-1');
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
