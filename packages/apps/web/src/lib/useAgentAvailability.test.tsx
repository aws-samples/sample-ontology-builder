import {
  QueryClient,
  QueryClientProvider,
  focusManager,
  onlineManager,
} from '@tanstack/react-query';
import { act, cleanup, renderHook } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, expect, test, vi } from 'vitest';
import { agentTurns } from './agentChat';
import { keys } from './query-keys';
import { useAgentAvailability } from './useAgentAvailability';

const flush = async (ms = 0) => {
  await act(() => vi.advanceTimersByTimeAsync(ms));
  await act(() => vi.advanceTimersByTimeAsync(1));
};
function setup(
  initial = 'a',
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } }),
) {
  vi.useFakeTimers();
  const view = renderHook(({ conversation }) => useAgentAvailability('p', conversation, true), {
    initialProps: { conversation: initial },
    wrapper: ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  });
  return { ...view, client };
}
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
  focusManager.setFocused(undefined);
  onlineManager.setOnline(true);
});

test('idle availability is read once without polling', async () => {
  const read = vi.spyOn(agentTurns, 'availability').mockResolvedValue({ busy: false });
  const { result, client } = setup();
  await flush();
  await flush(30_000);
  expect(result.current.busy).toBe(false);
  expect(read).toHaveBeenCalledOnce();
  client.clear();
});

test('a known busy slot is checked until free, then polling stops', async () => {
  const read = vi
    .spyOn(agentTurns, 'availability')
    .mockResolvedValueOnce({ busy: true })
    .mockResolvedValue({ busy: false });
  const { result, client } = setup();
  await flush();
  expect(result.current.busy).toBe(true);
  await flush(5000);
  expect(result.current.busy).toBe(false);
  await flush(30_000);
  expect(read).toHaveBeenCalledTimes(2);
  client.clear();
});

test('old cached busy data does not block a reopened conversation before it is revalidated', async () => {
  let finish: (value: { busy: boolean }) => void = () => {};
  vi.spyOn(agentTurns, 'availability').mockImplementation(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  const client = new QueryClient();
  client.setQueryData([...keys.agentAvailability('p'), 'a'], { busy: true });
  const { result } = setup('a', client);
  expect(result.current.busy).toBe(false);
  await act(async () => finish({ busy: false }));
  await flush();
  expect(result.current.busy).toBe(false);
  client.clear();
});

test('switching conversation reads the current server state rather than another conversation cache', async () => {
  const read = vi
    .spyOn(agentTurns, 'availability')
    .mockResolvedValueOnce({ busy: true })
    .mockResolvedValue({ busy: false });
  const { result, rerender, client } = setup();
  await flush();
  expect(result.current.busy).toBe(true);
  rerender({ conversation: 'b' });
  expect(result.current.busy).toBe(false);
  await flush();
  expect(read).toHaveBeenCalledTimes(2);
  expect(result.current.busy).toBe(false);
  client.clear();
});

test('an unavailable advisory endpoint releases its old flag and leaves POST authoritative', async () => {
  const read = vi
    .spyOn(agentTurns, 'availability')
    .mockResolvedValueOnce({ busy: true })
    .mockRejectedValue(new Error('Unavailable'));
  const { result, client } = setup();
  await flush();
  expect(result.current.busy).toBe(true);
  await flush(5000);
  expect(result.current.busy).toBe(false);
  await flush(30_000);
  expect(read).toHaveBeenCalledTimes(2);
  client.clear();
});

test('focus and reconnect revalidate an idle slot without an idle timer', async () => {
  const read = vi.spyOn(agentTurns, 'availability').mockResolvedValue({ busy: false });
  const { client } = setup();
  await flush();
  expect(read).toHaveBeenCalledOnce();
  await act(async () => {
    focusManager.setFocused(false);
    focusManager.setFocused(true);
  });
  await flush();
  expect(read).toHaveBeenCalledTimes(2);
  await act(async () => {
    onlineManager.setOnline(false);
    onlineManager.setOnline(true);
  });
  await flush();
  expect(read).toHaveBeenCalledTimes(3);
  client.clear();
});
