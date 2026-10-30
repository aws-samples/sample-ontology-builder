import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { keys } from './query-keys';
import { useKnowledge } from './useKnowledge';

function KnowledgeState() {
  const read = useKnowledge('project-a');
  return (
    <output data-testid="knowledge-state">
      {read.data
        ? `version ${read.data.version.version}`
        : read.data === null
          ? 'empty'
          : 'pending'}
    </output>
  );
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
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
