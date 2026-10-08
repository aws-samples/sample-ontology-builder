import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { afterEach, vi } from 'vitest';
import { AppShell } from './AppShell';

function renderAt(path: string) {
  vi.stubGlobal(
    'fetch',
    vi.fn(
      async () =>
        new Response(JSON.stringify({ id: 'project-1', name: '게임 분석', description: '' })),
    ),
  );
  const router = createMemoryRouter(
    [{ element: <AppShell />, children: [{ path: '*', element: null }] }],
    { initialEntries: [path] },
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
}

afterEach(() => vi.unstubAllGlobals());

test('inside a project the header links back to all projects', async () => {
  renderAt('/projects/project-1');

  const back = await screen.findByRole('link', { name: '모든 프로젝트로 돌아가기: 게임 분석' });
  expect(back).toHaveAttribute('href', '/');
});

test('the header falls back to a plain label when the project cannot be loaded', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => new Response(JSON.stringify({ detail: 'missing' }), { status: 404 })),
  );
  const router = createMemoryRouter(
    [{ element: <AppShell />, children: [{ path: '*', element: null }] }],
    { initialEntries: ['/projects/project-missing'] },
  );
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );

  expect(
    await screen.findByRole('link', { name: '모든 프로젝트로 돌아가기: 모든 프로젝트' }),
  ).toBeInTheDocument();
});

test('the project list has no back link', () => {
  renderAt('/');

  expect(screen.queryByRole('link', { name: /모든 프로젝트로 돌아가기/ })).toBeNull();
});
