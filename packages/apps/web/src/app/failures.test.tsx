import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter, RouterProvider, type RouteObject } from 'react-router';
import { afterEach, beforeAll, expect, test, vi } from 'vitest';
import { sideKnowledge } from '../test-knowledge';
import { routes } from './App';
import { RouteError } from './RouteError';

afterEach(() => vi.unstubAllGlobals());

// The project page's code, fetched once before the tests: the router loads it lazily, and
// its first transform here can take longer than a find waits (the page still loading). What
// these tests read is how a failure is said, not how long the code takes to come.
beforeAll(async () => {
  await import('../pages/project/ProjectPage');
}, 60_000);

const project = { id: 'p1', name: 'analytics', description: '', role: 'owner' };
const source = {
  id: 's1',
  project_id: 'p1',
  name: 'warehouse',
  config: { databases: ['db'] },
  capture: { table_count: 1, captured_at: '2026-09-23T00:00:00Z' },
  last_error: '',
};
const fail = (status: number, detail = `failed ${status}`) => Response.json({ detail }, { status });

/** The app's own routes at an address, over an API answering as `api` says. */
function at(path: string, api: (url: string) => Response | null, tree: RouteObject[] = routes) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => api(url) ?? sideKnowledge(url) ?? fail(500)),
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createMemoryRouter(tree, { initialEntries: [path] });
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return router;
}

test('an address with no page says so inside the shell, with the way back', async () => {
  at('/nowhere/at/all', (url) =>
    url.endsWith('/projects') ? Response.json({ projects: [] }) : null,
  );
  expect(await screen.findByRole('heading', { name: '찾는 화면이 없습니다' })).toBeInTheDocument();
  expect(screen.getByRole('link', { name: '모든 프로젝트로' })).toHaveAttribute('href', '/');
  expect(screen.getByRole('banner')).toBeInTheDocument();
});

test("a project that is not there, or not this person's, has no page", async () => {
  for (const status of [404, 403]) {
    at('/projects/p1', (url) => (url.endsWith('/projects/p1') ? fail(status) : null));
    expect(
      await screen.findAllByRole('heading', { name: '찾는 화면이 없습니다' }),
    ).not.toHaveLength(0);
    document.body.innerHTML = '';
  }
});

test('a page that throws while drawing shows the error page, not the router developer screen', async () => {
  vi.spyOn(console, 'error').mockImplementation(() => {});
  const Throws = () => {
    throw new Error('boom');
  };
  at('/', () => null, [{ path: '/', element: <Throws />, errorElement: <RouteError /> }]);
  expect(
    await screen.findByRole('heading', { name: '화면을 그리다 문제가 생겼습니다' }),
  ).toBeInTheDocument();
  expect(screen.getByRole('button', { name: '다시 불러오기' })).toBeInTheDocument();
  expect(screen.queryByText(/boom/)).toBeNull();
  vi.restoreAllMocks();
});

test('a project whose own read fails says it failed and reads again on asking', async () => {
  let answers = 0;
  at('/projects/p1', (url) => {
    if (url.endsWith('/projects/p1')) return answers++ ? Response.json(project) : fail(503);
    return null;
  });
  const failed = await screen.findByRole('alert');
  expect(failed).toHaveTextContent('불러오지 못했습니다');
  expect(failed).toHaveTextContent('failed 503');
  await userEvent.click(within(failed).getByRole('button', { name: '다시 시도' }));
  expect(await screen.findByRole('button', { name: '질문 보내기' })).toBeInTheDocument();
});

test('every read of a project failing is said as a failure, never as a project with nothing', async () => {
  at('/projects/p1', (url) => (url.endsWith('/projects/p1') ? Response.json(project) : null));
  const failed = await screen.findAllByRole('alert');
  expect(failed.some((a) => /불러오지 못했습니다/.test(a.textContent ?? ''))).toBe(true);
  // The empty states a project with nothing shows are not shown for one that failed to read.
  expect(screen.queryByText('아직 연결된 데이터가 없습니다')).toBeNull();
});

test('no knowledge applied yet is empty, not a failure', async () => {
  at('/projects/p1', (url) => {
    if (url.endsWith('/projects/p1')) return Response.json(project);
    if (url.endsWith('/knowledge/pages')) return fail(404, 'no knowledge yet');
    if (url.endsWith('/sources')) return Response.json({ sources: [source] });
    if (url.split('?')[0].endsWith('/documents')) return Response.json({ documents: [] });
    if (url.endsWith('/conversations')) return Response.json({ conversations: [] });
    if (url.includes('/knowledge/changes')) return Response.json({ changes: [] });
    if (url.includes('/knowledge/versions')) return Response.json({ versions: [] });
    if (url.includes('/analyses')) return Response.json({ analyses: [] });
    if (url.includes('/fallthroughs')) return Response.json({ passed_on: 0, questions: [] });
    return null;
  });
  expect(await screen.findByRole('button', { name: '질문 보내기' })).toBeInTheDocument();
  await screen.findAllByText('analytics');
  expect(screen.queryByRole('alert')).toBeNull();
});
