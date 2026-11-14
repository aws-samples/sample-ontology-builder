import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import { McpAccessScope } from './McpAccessScope';

const config = {
  url: 'https://knoria.example/api/mcp',
  clientId: 'all-client',
  issuer: 'https://issuer.example',
  scope: 'knoria/access',
  callbackUrls: [],
};
afterEach(() => vi.unstubAllGlobals());
// The dialog's list of the person's own connections reads the same path with GET.
const listing = (url: string, init?: RequestInit) =>
  url.endsWith('/mcp-connections') && !init?.method
    ? Response.json({ connections: [], count: 0, limit: 20 })
    : undefined;

test('the default connection is restricted to the current project', async () => {
  const fetch = vi.fn(
    async (url: string, init?: RequestInit) =>
      listing(url, init) ??
      Response.json({ client_id: 'limited-client', project_ids: ['p1'], subject: 'alice' }),
  );
  vi.stubGlobal('fetch', fetch);
  const prepared = vi.fn();
  render(<McpAccessScope projectId="p1" config={config} onPrepared={prepared} />);
  expect(screen.getByRole('radio', { name: '현재 프로젝트만' })).toBeChecked();
  expect(prepared).not.toHaveBeenCalled();
  await userEvent.click(screen.getByRole('button', { name: '이 범위로 연결 준비' }));
  await waitFor(() =>
    expect(prepared).toHaveBeenCalledWith({
      ...config,
      clientId: 'limited-client',
      projectIds: ['p1'],
      subject: 'alice',
    }),
  );
  expect(fetch).toHaveBeenCalledWith(
    '/api/projects/p1/mcp-connections',
    expect.objectContaining({
      method: 'POST',
      body: JSON.stringify({ mode: 'current', project_ids: ['p1'] }),
    }),
  );
});

test('multiple-project selection sends only checked IDs and all is an explicit choice', async () => {
  const fetch = vi.fn(
    async (url: string, init?: RequestInit) =>
      listing(url, init) ??
      (url === '/api/projects'
        ? Response.json({
            projects: [
              { id: 'p1', name: '첫 프로젝트' },
              { id: 'p2', name: '둘째 프로젝트' },
            ],
          })
        : Response.json({
            client_id: 'two-project-client',
            project_ids: ['p1', 'p2'],
            subject: 'alice',
          })),
  );
  vi.stubGlobal('fetch', fetch);
  const prepared = vi.fn();
  render(<McpAccessScope projectId="p1" config={config} onPrepared={prepared} />);
  await userEvent.click(screen.getByRole('radio', { name: '여러 프로젝트 선택' }));
  await userEvent.click(await screen.findByRole('checkbox', { name: '둘째 프로젝트' }));
  await userEvent.click(screen.getByRole('button', { name: '이 범위로 연결 준비' }));
  await waitFor(() =>
    expect(prepared).toHaveBeenLastCalledWith({
      ...config,
      clientId: 'two-project-client',
      projectIds: ['p1', 'p2'],
      subject: 'alice',
    }),
  );
  expect(fetch).toHaveBeenCalledWith(
    '/api/projects/p1/mcp-connections',
    expect.objectContaining({
      body: JSON.stringify({ mode: 'selected', project_ids: ['p1', 'p2'] }),
    }),
  );
  await userEvent.click(screen.getByRole('radio', { name: '전체 프로젝트' }));
  expect(prepared).toHaveBeenLastCalledWith({ ...config, projectIds: null });
});

test('a failed restricted connection never falls back to account-wide access', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(
      async (url: string, init?: RequestInit) =>
        listing(url, init) ?? Response.json({ detail: 'not deployed' }, { status: 503 }),
    ),
  );
  const prepared = vi.fn();
  render(<McpAccessScope projectId="p1" config={config} onPrepared={prepared} />);
  await userEvent.click(screen.getByRole('button', { name: '이 범위로 연결 준비' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('서버 업데이트가 필요합니다');
  expect(prepared).not.toHaveBeenCalled();
});

test('a late preparation response cannot restore a previous scope', async () => {
  let finish!: (response: Response) => void;
  vi.stubGlobal(
    'fetch',
    vi.fn(
      async (url: string, init?: RequestInit) =>
        listing(url, init) ??
        new Promise<Response>((resolve) => {
          finish = resolve;
        }),
    ),
  );
  const prepared = vi.fn();
  render(<McpAccessScope projectId="p1" config={config} onPrepared={prepared} />);
  await userEvent.click(screen.getByRole('button', { name: '이 범위로 연결 준비' }));
  await userEvent.click(screen.getByRole('radio', { name: '전체 프로젝트' }));
  await act(async () => {
    finish(Response.json({ client_id: 'old-client', project_ids: ['p1'], subject: 'alice' }));
  });
  expect(prepared).toHaveBeenLastCalledWith({ ...config, projectIds: null });
  expect(prepared).not.toHaveBeenCalledWith(expect.objectContaining({ clientId: 'old-client' }));
});

test('own connections show their projects and usage, and revoke only after a confirmation', async () => {
  let connections = [
    {
      client_id: 'limited-client',
      projects: [{ id: 'p1', name: '첫 프로젝트' }],
      created_at: '2026-11-10T09:00:00Z',
      revoking: false,
    },
    {
      client_id: 'two-project-client',
      projects: [
        { id: 'p1', name: '첫 프로젝트' },
        { id: 'p9', name: null },
      ],
      created_at: '2026-11-12T09:00:00Z',
      revoking: false,
    },
  ];
  const fetch = vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === 'DELETE') {
      connections = connections.filter((c) => !url.endsWith(`/${c.client_id}`));
      return new Response(null, { status: 204 });
    }
    if (init?.method === 'POST')
      return Response.json({ client_id: 'limited-client', project_ids: ['p1'], subject: 'alice' });
    return Response.json({ connections, count: connections.length, limit: 20 });
  });
  vi.stubGlobal('fetch', fetch);
  const prepared = vi.fn();
  render(<McpAccessScope projectId="p1" config={config} onPrepared={prepared} />);
  await userEvent.click(screen.getByRole('button', { name: '이 범위로 연결 준비' }));
  await waitFor(() =>
    expect(prepared).toHaveBeenLastCalledWith(
      expect.objectContaining({ clientId: 'limited-client' }),
    ),
  );
  await userEvent.click(await screen.findByText('프로젝트 제한 연결'));
  expect(await screen.findByText('2/20')).toBeVisible();
  expect(screen.getByText('첫 프로젝트, 볼 수 없는 프로젝트')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '첫 프로젝트 연결 철회' }));
  const confirm = screen.getByRole('group', { name: '첫 프로젝트 연결 철회 확인' });
  expect(fetch).not.toHaveBeenCalledWith(
    expect.stringContaining('/limited-client'),
    expect.anything(),
  );
  await userEvent.click(within(confirm).getByRole('button', { name: '취소' }));
  expect(screen.queryByRole('group', { name: /연결 철회 확인/ })).toBeNull();
  await userEvent.click(screen.getByRole('button', { name: '첫 프로젝트 연결 철회' }));
  await userEvent.click(screen.getByRole('button', { name: '철회' }));
  expect(await screen.findByText('1/20')).toBeVisible();
  expect(fetch).toHaveBeenCalledWith(
    '/api/projects/p1/mcp-connections/limited-client',
    expect.objectContaining({ method: 'DELETE' }),
  );
  expect(screen.getByRole('status')).toHaveTextContent('연결을 철회했습니다.');
  // The settings prepared for the revoked client are withdrawn, never left to copy.
  expect(prepared).toHaveBeenLastCalledWith(null);
  expect(screen.getByRole('button', { name: '이 범위로 연결 준비' })).toBeVisible();
});

test('reaching the limit opens the list so a connection can be revoked', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (_url: string, init?: RequestInit) =>
      init?.method === 'POST'
        ? Response.json({ detail: 'limit' }, { status: 429 })
        : Response.json({
            connections: [
              {
                client_id: 'old',
                projects: [{ id: 'p2', name: '둘째 프로젝트' }],
                created_at: '2026-11-01T00:00:00Z',
                revoking: true,
              },
            ],
            count: 20,
            limit: 20,
          }),
    ),
  );
  render(<McpAccessScope projectId="p1" config={config} onPrepared={vi.fn()} />);
  await userEvent.click(screen.getByRole('button', { name: '이 범위로 연결 준비' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('사용하지 않는 연결을 철회하세요');
  expect(screen.getByText('20/20')).toBeVisible();
  expect(screen.getByText(/철회를 마치지 못했습니다/)).toBeVisible();
  expect(screen.getByRole('button', { name: '둘째 프로젝트 연결 철회' })).toBeVisible();
});
