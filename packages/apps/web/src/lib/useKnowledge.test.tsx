import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { keys } from './query-keys';
import { useKnowledge } from './useKnowledge';
import { liveRealtime, realtimeWrapper, TICKET } from '../test-realtime';
import { setRealtimeEnabled } from './realtime';

function KnowledgeState({ project = 'project-a' }: { project?: string }) {
  const read = useKnowledge(project);
  return (
    <output data-testid="knowledge-state">
      {read.data
        ? `version ${read.data.version.version}`
        : read.data === null
          ? 'empty'
          : read.isError
            ? 'error'
            : 'pending'}
    </output>
  );
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.useRealTimers();
  setRealtimeEnabled(false);
});

test('an authority reset aborts the obsolete knowledge request and reads the new snapshot', async () => {
  const aborted = vi.fn();
  const signals: AbortSignal[] = [];
  const fetch = vi.fn((_url: string, init?: RequestInit) => {
    const signal = init!.signal!;
    signals.push(signal);
    if (signals.length === 1)
      return new Promise<Response>((_resolve, reject) => {
        signal.addEventListener('abort', () => {
          aborted();
          reject(signal.reason);
        });
      });
    return Promise.resolve(
      Response.json({
        encoding: 'json',
        data: { version: { version: 2 }, snapshot: { tables: [] } },
      }),
    );
  });
  vi.stubGlobal('fetch', fetch);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <KnowledgeState />
    </QueryClientProvider>,
  );
  await waitFor(() => expect(fetch).toHaveBeenCalledOnce());
  await act(async () => {
    await client.resetQueries({ queryKey: keys.project('project-a') });
  });
  expect(aborted).toHaveBeenCalledOnce();
  expect(signals[0].aborted).toBe(true);
  expect(signals[1].aborted).toBe(false);
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(await screen.findByText('version 2')).toBeInTheDocument();
  expect(screen.queryByText('empty')).toBeNull();
  client.clear();
});

function authorityFixture() {
  vi.useFakeTimers();
  const live = liveRealtime();
  const reads: { url: string; signal?: AbortSignal | null }[] = [];
  let forbidden = false;
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      if (url.endsWith('/realtime/ticket')) return Response.json(TICKET);
      reads.push({ url, signal: init?.signal });
      if (forbidden) return Response.json({ detail: 'Access revoked' }, { status: 403 });
      return Response.json({
        encoding: 'json',
        data: { version: { version: url.includes('project-b') ? 2 : 1 }, snapshot: { tables: [] } },
      });
    }),
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return {
    live,
    client,
    reads,
    revoke: () => {
      forbidden = true;
    },
  };
}
const flush = async (ms = 0) => {
  await act(() => vi.advanceTimersByTimeAsync(ms));
  await act(() => vi.advanceTimersByTimeAsync(1));
};

test('the initial authority starts one knowledge read instead of cancelling a speculative read', async () => {
  const { live, client, reads } = authorityFixture();
  render(<KnowledgeState />, { wrapper: realtimeWrapper(client) });
  await flush();
  expect(reads).toHaveLength(0);
  expect(screen.getByText('pending')).toBeInTheDocument();
  live.open();
  await flush(300);
  expect(reads).toHaveLength(1);
  expect(reads[0].signal?.aborted).toBe(false);
  expect(screen.getByText('version 1')).toBeInTheDocument();
  client.clear();
});

test('a different project waits for its own authority and never reuses the previous grant', async () => {
  const { live, client, reads } = authorityFixture();
  const view = render(<KnowledgeState />, { wrapper: realtimeWrapper(client) });
  await flush();
  live.open();
  await flush(300);
  view.rerender(<KnowledgeState project="project-b" />);
  await flush();
  expect(reads.filter((read) => read.url.includes('project-b'))).toHaveLength(0);
  expect(screen.queryByText('version 1')).toBeNull();
  live.open();
  await flush(300);
  expect(reads.filter((read) => read.url.includes('project-b'))).toHaveLength(1);
  expect(screen.getByText('version 2')).toBeInTheDocument();
  client.clear();
});

test('a failed realtime handshake falls back to REST without leaving knowledge blocked', async () => {
  const { client, reads } = authorityFixture();
  render(<KnowledgeState />, { wrapper: realtimeWrapper(client) });
  await flush();
  expect(reads).toHaveLength(0);
  // A socket that never opens loses its handshake; the ordinary REST path remains.
  await flush(10_200);
  expect(reads).toHaveLength(1);
  expect(screen.getByText('version 1')).toBeInTheDocument();
  client.clear();
});

test('revocation still clears the previous knowledge immediately and rechecks access', async () => {
  const { live, client, reads, revoke } = authorityFixture();
  render(<KnowledgeState />, { wrapper: realtimeWrapper(client) });
  await flush();
  live.open();
  await flush(300);
  expect(screen.getByText('version 1')).toBeInTheDocument();
  revoke();
  await act(async () =>
    live.sockets.at(-1)!.receive({ type: 'access_changed', project_id: 'project-a' }),
  );
  await flush(20);
  expect(screen.queryByText('version 1')).toBeNull();
  expect(screen.getByText('error')).toBeInTheDocument();
  expect(reads.length).toBeGreaterThan(1);
  client.clear();
});
