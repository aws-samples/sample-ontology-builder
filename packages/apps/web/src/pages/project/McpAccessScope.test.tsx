import { act, render, screen, waitFor } from '@testing-library/react';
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

test('the default connection is restricted to the current project', async () => {
  const fetch = vi.fn(async () =>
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
  const fetch = vi.fn(async (url: string) =>
    url === '/api/projects'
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
        }),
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
    vi.fn(async () => Response.json({ detail: 'not deployed' }, { status: 503 })),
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
      () =>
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
