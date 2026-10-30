import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, expect, test, vi } from 'vitest';
import { useLatestAnalysis, useProposingAnalysis } from '../pages/source/AnalysisProgress';
import { useProjectActivity } from './activity';
import { analysesApi, type AnalysisRun } from './analyses';
import { keys } from './query-keys';

const run = (id: string, status: AnalysisRun['status']) =>
  ({
    id,
    source_id: 's1',
    status,
    stage: status === 'running' ? 'profile' : 'done',
    knowledge_version: status === 'succeeded' ? 1 : null,
  }) as AnalysisRun;

function setup() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  });
  return {
    client,
    wrapper: ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  };
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

test('latest analysis requests one full run record and forwards cancellation', async () => {
  const fetch = vi.fn(async () => Response.json({ analyses: [], next: null }));
  vi.stubGlobal('fetch', fetch);
  const controller = new AbortController();
  await analysesApi.latest('project/one', 'source/one', controller.signal);
  expect(fetch).toHaveBeenCalledWith(
    '/api/projects/project%2Fone/sources/source%2Fone/analyses?limit=1',
    expect.objectContaining({ signal: controller.signal }),
  );
});

test('latest status consumers share one read while proposal lookup retains the full history', async () => {
  const newest = run('new', 'running');
  const published = run('old', 'succeeded');
  const latest = vi.spyOn(analysesApi, 'latest').mockResolvedValue({ analyses: [newest] });
  const history = vi
    .spyOn(analysesApi, 'list')
    .mockResolvedValue({ analyses: [newest, published] });
  const { client, wrapper } = setup();
  const view = renderHook(
    () => ({
      activity: useProjectActivity('p1', ['s1']),
      latest: useLatestAnalysis('p1', 's1'),
      proposed: useProposingAnalysis('p1', 's1', null),
    }),
    { wrapper },
  );
  await waitFor(() => expect(view.result.current.proposed.data?.id).toBe('old'));
  expect(view.result.current.latest.data?.id).toBe('new');
  expect(view.result.current.activity.running.map((item) => item.id)).toEqual(['new']);
  expect(latest).toHaveBeenCalledOnce();
  expect(history).toHaveBeenCalledOnce();
  expect(client.getQueryData(keys.analyses('p1', 's1'))).toEqual({
    analyses: [newest, published],
  });
  expect(client.getQueryData(keys.latestAnalysis('p1', 's1'))).toEqual({ analyses: [newest] });
  await act(async () => {
    await client.invalidateQueries({ queryKey: keys.analyses('p1', 's1') });
  });
  expect(latest).toHaveBeenCalledTimes(2);
  expect(history).toHaveBeenCalledTimes(2);
});

test('a latest run finishing still refreshes knowledge and sources and announces completion', async () => {
  let current = run('new', 'running');
  vi.spyOn(analysesApi, 'latest').mockImplementation(async () => ({ analyses: [current] }));
  const { client, wrapper } = setup();
  client.setQueryData(keys.knowledge.active('p1'), { snapshot: {} });
  client.setQueryData(keys.sources('p1'), { sources: [] });
  const view = renderHook(() => useProjectActivity('p1', ['s1']), { wrapper });
  await waitFor(() => expect(view.result.current.running[0]?.id).toBe('new'));
  current = run('new', 'succeeded');
  await act(async () => {
    await client.invalidateQueries({ queryKey: keys.latestAnalysis('p1', 's1') });
  });
  await waitFor(() => expect(view.result.current.finished?.id).toBe('new'));
  expect(view.result.current.running).toEqual([]);
  expect(client.getQueryState(keys.knowledge.active('p1'))?.isInvalidated).toBe(true);
  expect(client.getQueryState(keys.sources('p1'))?.isInvalidated).toBe(true);
});
