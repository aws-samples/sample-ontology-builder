import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ReactNode } from 'react';
import { vi } from 'vitest';
import { setRealtimeEnabled } from './lib/realtime';
import { RealtimeProvider } from './lib/useRealtime';

/** A WebSocket that acknowledges every subscription and ping it is sent, as the router does. */
export class FakeSocket {
  static CONNECTING = 0;
  static OPEN = 1;
  static CLOSING = 2;
  static CLOSED = 3;
  readyState = FakeSocket.CONNECTING;
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  onerror: (() => void) | null = null;
  subscriptions: { project_id: string; topics: { kind: string }[] }[] = [];
  send = vi.fn((body: string) => {
    const message = JSON.parse(body);
    if (message.action === 'ping') this.receive({ type: 'pong' });
    if (message.action !== 'subscribe') return;
    this.subscriptions = message.subscriptions;
    const grants = Object.fromEntries(
      (message.subscriptions as { project_id: string }[]).map((s) => [s.project_id, 'scope']),
    );
    this.receive({ type: 'subscribed', revision: message.revision, rejected: [], grants });
  });
  receive(message: unknown) {
    this.onmessage?.({ data: JSON.stringify(message) });
  }
  close() {
    this.readyState = FakeSocket.CLOSED;
    this.onclose?.();
  }
}

export const TICKET = {
  url: 'wss://events.example/live',
  ticket: 'ticket.opaque',
  expires_at: Date.now() / 1000 + 3600,
};

/**
 * Realtime on, over fake sockets: `open()` connects the one the app made, `changed()`
 * notifies a change. A test's fetch answers POST /realtime/ticket with TICKET.
 */
export function liveRealtime() {
  setRealtimeEnabled(true);
  const sockets: FakeSocket[] = [];
  vi.stubGlobal(
    'WebSocket',
    class extends FakeSocket {
      constructor() {
        super();
        sockets.push(this);
      }
    },
  );
  let sequence = 0;
  return {
    sockets,
    open() {
      const socket = sockets.at(-1)!;
      socket.readyState = FakeSocket.OPEN;
      socket.onopen?.();
    },
    changed(project_id: string, kind: string, resource_id = '', related_id = '') {
      sockets.at(-1)!.receive({
        type: 'changed',
        id: `event-${++sequence}`,
        project_id,
        kind,
        resource_id,
        related_id,
      });
    },
  };
}

export function realtimeWrapper(client: QueryClient) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return (
      <QueryClientProvider client={client}>
        <RealtimeProvider>{children}</RealtimeProvider>
      </QueryClientProvider>
    );
  };
}

/** The calls of a fetch mock to URLs ending in `path` (query strings ignored). */
export function callsTo(fetch: { mock: { calls: unknown[][] } }, path: string) {
  return fetch.mock.calls.filter(([url]) => String(url).split('?')[0].endsWith(path)).length;
}
