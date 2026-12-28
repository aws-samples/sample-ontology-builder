import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { afterEach, vi } from 'vitest';
import { AppShell } from './AppShell';
import { useContext } from 'react';
import { WorkspaceChromeContext } from './HeaderSlot';

function WorkspaceChrome() {
  const chrome = useContext(WorkspaceChromeContext);
  return (
    <aside>
      {chrome?.project}
      {chrome?.controls}
    </aside>
  );
}

function renderAt(path: string) {
  vi.stubGlobal(
    'fetch',
    vi.fn(
      async () =>
        new Response(JSON.stringify({ id: 'project-1', name: '게임 분석', description: '' })),
    ),
  );
  const router = createMemoryRouter(
    [{ element: <AppShell />, children: [{ path: '*', element: <WorkspaceChrome /> }] }],
    { initialEntries: [path] },
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
}

afterEach(() => vi.unstubAllGlobals());

test('inside a project the sidebar gets the project title without a top bar', async () => {
  renderAt('/projects/project-1');

  // The way back is the conversation sidebar's own link (ConversationMenu); the shell
  // gives the sidebar only the authorized project name.
  expect(await screen.findByText('게임 분석')).toBeInTheDocument();
  expect(screen.queryByRole('link', { name: /모든 프로젝트로 돌아가기/ })).toBeNull();
  expect(screen.queryByRole('banner')).toBeNull();
});

test('the sidebar shows no project name when the project cannot be loaded', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => new Response(JSON.stringify({ detail: 'missing' }), { status: 404 })),
  );
  const router = createMemoryRouter(
    [{ element: <AppShell />, children: [{ path: '*', element: <WorkspaceChrome /> }] }],
    { initialEntries: ['/projects/project-missing'] },
  );
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );

  // An unavailable project shows no name, never another project's or a loading text.
  const title = await screen.findByRole('complementary');
  await waitFor(() => expect(title.querySelector('strong')).not.toHaveAttribute('aria-busy'));
  expect(title.querySelector('strong')).toHaveTextContent('');
});

test('the project list has no back link', () => {
  renderAt('/');

  expect(screen.queryByRole('link', { name: /모든 프로젝트로 돌아가기/ })).toBeNull();
});

test('the header draws its line only between the brand and the way back', () => {
  renderAt('/');

  expect(document.querySelector('.header-divider')).toBeNull();
});
