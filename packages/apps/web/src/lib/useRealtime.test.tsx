import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, render, screen } from '@testing-library/react';
import { StrictMode } from 'react';
import { afterEach, expect, test, vi } from 'vitest';
import { setRealtimeEnabled } from './realtime';
import { RealtimeProvider, useRealtimeQuery } from './useRealtime';

function Observed() {
  const state = useRealtimeQuery('p', 'question', ['project', 'p', 'job'], 'q');
  return <span>{state}</span>;
}

afterEach(() => {
  cleanup();
  setRealtimeEnabled(false);
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

test('StrictMode cleanup and remount leave one usable connection and dispose it on unmount', async () => {
  vi.useFakeTimers();
  setRealtimeEnabled(true);
  class Socket {
    static CONNECTING = 0;
    static OPEN = 1;
    static CLOSED = 3;
    readyState = 0;
    onopen: (() => void) | null = null;
    onmessage: ((event: { data: string }) => void) | null = null;
    onclose: (() => void) | null = null;
    onerror: (() => void) | null = null;
    send = vi.fn((body: string) => {
      const message = JSON.parse(body);
      if (message.action === 'subscribe')
        this.onmessage?.({
          data: JSON.stringify({
            type: 'subscribed',
            revision: message.revision,
            rejected: [],
            grants: { p: 'scope' },
          }),
        });
    });
    constructor() {
      sockets.push(this);
    }
    close() {
      this.readyState = 3;
      this.onclose?.();
    }
  }
  const sockets: Socket[] = [];
  vi.stubGlobal('WebSocket', Socket);
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => ({
      ok: true,
      status: 200,
      json: async () => ({
        url: 'wss://events.example/live',
        ticket: 'ticket.opaque',
        expires_at: Date.now() / 1000 + 3600,
      }),
    })),
  );
  const queries = new QueryClient();
  const view = render(
    <StrictMode>
      <QueryClientProvider client={queries}>
        <RealtimeProvider>
          <Observed />
        </RealtimeProvider>
      </QueryClientProvider>
    </StrictMode>,
  );
  await act(() => vi.advanceTimersByTimeAsync(0));
  const open = sockets.filter((socket) => socket.readyState !== 3);
  expect(open).toHaveLength(1);
  open[0].readyState = 1;
  await act(async () => {
    open[0].onopen?.();
    await vi.advanceTimersByTimeAsync(0);
  });
  expect(screen.getByText('live')).toBeInTheDocument();
  view.unmount();
  await act(() => vi.advanceTimersByTimeAsync(100_000));
  expect(sockets.every((socket) => socket.readyState === 3)).toBe(true);
  queries.clear();
});
