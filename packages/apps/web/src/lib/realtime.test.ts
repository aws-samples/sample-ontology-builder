import { QueryClient, QueryObserver } from '@tanstack/react-query';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { RealtimeClient, combineLive, liveInterval, observeChanges } from './realtime';
import { ChangedQueries } from './useRealtime';

class Socket {
  readyState: number = WebSocket.CONNECTING;
  onopen: (() => void) | null = null;
  onmessage: ((message: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  onerror: (() => void) | null = null;
  sent: Record<string, unknown>[] = [];
  send = (body: string) => this.sent.push(JSON.parse(body));
  open() {
    this.readyState = WebSocket.OPEN;
    this.onopen?.();
  }
  receive(message: unknown) {
    this.onmessage?.({ data: JSON.stringify(message) });
  }
  close() {
    this.readyState = WebSocket.CLOSED;
    this.onclose?.();
  }
  ack(rejected: unknown[] = [], grants: Record<string, string> = { p: 'scope' }) {
    const selection = this.sent.filter((m) => m.action === 'subscribe').at(-1)!;
    this.receive({ type: 'subscribed', revision: selection.revision, rejected, grants });
  }
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.spyOn(Math, 'random').mockReturnValue(0.5);
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

function client() {
  const sockets: Socket[] = [];
  const access = vi.fn();
  const mint = vi.fn(async () => ({
    url: 'wss://events.example/live',
    ticket: 'ticket.opaque',
    expires_at: Date.now() / 1000 + 3600,
  }));
  const connection = new RealtimeClient(access, true, mint, () => {
    const socket = new Socket();
    sockets.push(socket);
    return socket as unknown as WebSocket;
  });
  return { connection, sockets, mint, access };
}

test('many observers share one connection and one subscription per kind', async () => {
  const { connection, sockets, mint } = client();
  const changes = Array.from({ length: 100 }, () => vi.fn());
  const stops = changes.map((changed, i) =>
    connection.watch('p', { kind: 'question', resource_id: `q${i}` }, changed, vi.fn()),
  );
  await vi.advanceTimersByTimeAsync(0);
  expect(sockets).toHaveLength(1);
  sockets[0].open();
  await vi.advanceTimersByTimeAsync(0);
  expect(sockets[0].sent[0]).toMatchObject({
    subscriptions: [{ project_id: 'p', topics: [{ kind: 'question', resource_id: '' }] }],
  });
  sockets[0].ack();
  expect(changes.every((changed) => changed.mock.calls.length === 1)).toBe(true);
  for (const stop of stops) stop();
  await vi.advanceTimersByTimeAsync(100_000);
  expect(mint).toHaveBeenCalledTimes(1);
  expect(sockets[0].readyState).toBe(WebSocket.CLOSED);
  connection.close();
});

test('snapshot follows subscription ack; duplicate events and other resources do not refetch', async () => {
  const { connection, sockets } = client();
  const changed = vi.fn();
  connection.watch('p', { kind: 'question', resource_id: 'q' }, changed, vi.fn());
  await vi.advanceTimersByTimeAsync(0);
  sockets[0].open();
  await vi.advanceTimersByTimeAsync(0);
  const event = { type: 'changed', id: '1', project_id: 'p', kind: 'question', resource_id: 'q' };
  sockets[0].receive(event); // The stream can race ahead of the ack.
  expect(changed).not.toHaveBeenCalled();
  sockets[0].ack();
  expect(changed).toHaveBeenCalledTimes(1);
  sockets[0].receive(event);
  sockets[0].receive(event);
  sockets[0].receive({ ...event, id: '2', resource_id: 'other' });
  sockets[0].receive({ ...event, id: '3', project_id: 'other' });
  expect(changed).toHaveBeenCalledTimes(2);
  connection.close();
});

test('reconnection subscribes again and recovers the same data without resubmitting any command', async () => {
  const { connection, sockets, mint } = client();
  const changed = vi.fn();
  connection.watch('p', { kind: 'evaluation', resource_id: 'run' }, changed, vi.fn());
  await vi.advanceTimersByTimeAsync(0);
  sockets[0].open();
  await vi.advanceTimersByTimeAsync(0);
  sockets[0].ack();
  sockets[0].close();
  await vi.advanceTimersByTimeAsync(501);
  expect(sockets).toHaveLength(2);
  sockets[1].open();
  await vi.advanceTimersByTimeAsync(0);
  sockets[1].ack();
  expect(changed).toHaveBeenCalledTimes(2);
  expect(mint).toHaveBeenCalledTimes(2);
  expect(sockets.flatMap((s) => s.sent).every((m) => m.action === 'subscribe')).toBe(true);
  connection.close();
});

test('denied topics retain the permitted subscription and access changes clear cached permissions', async () => {
  const { connection, sockets, access } = client();
  const question = vi.fn(),
    document = vi.fn(),
    state = vi.fn();
  connection.watch('p', { kind: 'question', resource_id: 'q' }, question, vi.fn());
  connection.watch('p', { kind: 'document', resource_id: 'd' }, document, state);
  await vi.advanceTimersByTimeAsync(0);
  sockets[0].open();
  await vi.advanceTimersByTimeAsync(0);
  sockets[0].ack([{ project_id: 'p', topics: [{ kind: 'document', resource_id: '' }] }]);
  expect(question).toHaveBeenCalledTimes(1);
  expect(document).not.toHaveBeenCalled();
  expect(state).toHaveBeenLastCalledWith('denied');
  sockets[0].receive({ type: 'access_changed', project_id: 'p' });
  expect(access).toHaveBeenCalledWith('p');
  connection.close();
});

test('a silent handshake times out and a closed app never reconnects', async () => {
  const { connection, sockets, mint } = client();
  connection.watch('p', { kind: 'document' }, vi.fn(), vi.fn());
  await vi.advanceTimersByTimeAsync(10_000);
  expect(sockets[0].readyState).toBe(WebSocket.CLOSED);
  connection.close();
  await vi.advanceTimersByTimeAsync(100_000);
  expect(mint).toHaveBeenCalledTimes(1);
});

test('a scope change missed while disconnected clears cached results on the new ack', async () => {
  const { connection, sockets, access } = client();
  connection.watch('p', { kind: 'question', resource_id: 'q' }, vi.fn(), vi.fn());
  await vi.advanceTimersByTimeAsync(0);
  sockets[0].open();
  await vi.advanceTimersByTimeAsync(0);
  sockets[0].ack([], { p: 'wide' });
  expect(access).toHaveBeenCalledTimes(1);
  connection.refresh();
  await vi.advanceTimersByTimeAsync(0);
  sockets[0].ack([], { p: 'wide' });
  expect(access).toHaveBeenCalledTimes(1);
  sockets[0].close();
  await vi.advanceTimersByTimeAsync(501);
  sockets[1].open();
  await vi.advanceTimersByTimeAsync(0);
  sockets[1].ack([], { p: 'narrow' });
  expect(access).toHaveBeenCalledTimes(2);
  connection.close();
});

test('live jobs have only a long recovery interval and idle or denied jobs do not poll', () => {
  expect(liveInterval('live', true, 500)).toBe(60_000);
  expect(liveInterval('live', false, 20_000)).toBe(false);
  expect(liveInterval('recovering', true, 2000)).toBe(2000);
  expect(liveInterval('denied', true, 2000)).toBe(false);
});

test('a snapshot predating subscription is cancelled and a change during a read is read again', async () => {
  const queries = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const resolutions: ((value: string) => void)[] = [];
  const queryFn = vi.fn(() => new Promise<string>((resolve) => resolutions.push(resolve)));
  const observer = new QueryObserver(queries, { queryKey: ['job'], queryFn });
  const stop = observer.subscribe(() => undefined);
  const changes = new ChangedQueries(queries);
  changes.changed(['job'], true);
  await vi.advanceTimersByTimeAsync(120);
  expect(queryFn).toHaveBeenCalledTimes(2);
  resolutions[0]('old');
  await vi.advanceTimersByTimeAsync(0);
  expect(queries.getQueryData(['job'])).not.toBe('old');
  for (let n = 0; n < 30; n++) changes.changed(['job'], true);
  resolutions[1]('running');
  await vi.advanceTimersByTimeAsync(120);
  expect(queryFn).toHaveBeenCalledTimes(3);
  resolutions[2]('done');
  await vi.advanceTimersByTimeAsync(0);
  expect(queries.getQueryData(['job'])).toBe('done');
  changes.close();
  stop();
  queries.clear();
});

test('a related watcher hears its own source and changes that name none, not another source', async () => {
  const { connection, sockets } = client();
  const mine = vi.fn();
  const any = vi.fn();
  connection.watch('p', { kind: 'analysis', related_id: 's1' }, mine, vi.fn());
  connection.watch('p', { kind: 'analysis' }, any, vi.fn());
  await vi.advanceTimersByTimeAsync(0);
  sockets[0].open();
  await vi.advanceTimersByTimeAsync(0);
  // The relation is filtered here: the server is asked for the kind alone.
  expect(sockets[0].sent[0]).toMatchObject({
    subscriptions: [{ project_id: 'p', topics: [{ kind: 'analysis', resource_id: '' }] }],
  });
  expect(JSON.stringify(sockets[0].sent[0])).not.toContain('related');
  sockets[0].ack();
  mine.mockClear();
  any.mockClear();
  const changed = (id: string, related_id: string) =>
    sockets[0].receive({ type: 'changed', id, project_id: 'p', kind: 'analysis', related_id });
  changed('e1', 's2');
  expect(mine).not.toHaveBeenCalled();
  expect(any).toHaveBeenCalledTimes(1);
  changed('e2', 's1');
  expect(mine).toHaveBeenCalledTimes(1);
  // A local store's counter names no source: every source's history may be it.
  changed('e3', '');
  expect(mine).toHaveBeenCalledTimes(2);
  expect(any).toHaveBeenCalledTimes(3);
  connection.close();
});

test('several topics read as one state: live only when all are', () => {
  expect(combineLive(['live', 'live'])).toBe('live');
  expect(combineLive(['live', 'connecting'])).toBe('connecting');
  expect(combineLive(['connecting', 'connecting'])).toBe('connecting');
  expect(combineLive(['recovering', 'connecting'])).toBe('recovering');
  expect(combineLive(['denied', 'denied'])).toBe('denied');
  expect(combineLive(['off', 'off'])).toBe('off');
  expect(combineLive([])).toBe('off');
});

test('an observed loop waits for its change, a change before the wait is kept, and off it polls', async () => {
  const { connection, sockets } = client();
  const changes = observeChanges(connection, 'p', { kind: 'upload', resource_id: 'u1' });
  const signal = new AbortController().signal;
  await vi.advanceTimersByTimeAsync(0);
  sockets[0].open();
  await vi.advanceTimersByTimeAsync(0);
  sockets[0].ack();
  // The ack's snapshot: read once more at once.
  await changes.wait(1000, signal);
  let woke = false;
  const waiting = changes.wait(1000, signal).then(() => (woke = true));
  await vi.advanceTimersByTimeAsync(30_000);
  expect(woke).toBe(false);
  sockets[0].receive({
    type: 'changed',
    id: 'x',
    project_id: 'p',
    kind: 'upload',
    resource_id: 'u2',
  });
  await vi.advanceTimersByTimeAsync(0);
  expect(woke).toBe(false);
  sockets[0].receive({
    type: 'changed',
    id: 'y',
    project_id: 'p',
    kind: 'upload',
    resource_id: 'u1',
  });
  await waiting;
  // Changed between two waits: the next one does not sleep.
  sockets[0].receive({
    type: 'changed',
    id: 'z',
    project_id: 'p',
    kind: 'upload',
    resource_id: 'u1',
  });
  await changes.wait(1000, signal);
  // Live and silent, a wait still ends after the long recovery interval.
  const silent = changes.wait(1000, signal);
  await vi.advanceTimersByTimeAsync(60_000);
  await silent;
  changes.stop();
  await vi.advanceTimersByTimeAsync(100_000);
  expect(sockets[0].readyState).toBe(WebSocket.CLOSED);
  connection.close();

  const off = observeChanges(null, 'p', { kind: 'upload', resource_id: 'u1' });
  let polled = false;
  const poll = off.wait(1000, signal).then(() => (polled = true));
  await vi.advanceTimersByTimeAsync(999);
  expect(polled).toBe(false);
  await vi.advanceTimersByTimeAsync(1);
  await poll;
  const aborted = new AbortController();
  const pending = off.wait(1000, aborted.signal);
  aborted.abort();
  await expect(pending).rejects.toThrow('Aborted');
});

test('adding or removing panels only snapshots new watchers, while an explicit refresh rereads all', async () => {
  const { connection, sockets } = client();
  const knowledge = vi.fn();
  connection.watch('p', { kind: 'knowledge' }, knowledge, vi.fn());
  await vi.advanceTimersByTimeAsync(0);
  sockets[0].open();
  await vi.advanceTimersByTimeAsync(0);
  sockets[0].ack();
  expect(knowledge).toHaveBeenCalledTimes(1);

  const firstAnalysis = vi.fn();
  const stop = connection.watch(
    'p',
    { kind: 'analysis', related_id: 's1' },
    firstAnalysis,
    vi.fn(),
  );
  await vi.advanceTimersByTimeAsync(0);
  sockets[0].ack();
  expect(firstAnalysis).toHaveBeenCalledTimes(1);
  expect(knowledge).toHaveBeenCalledTimes(1);

  const anotherAnalysis = vi.fn();
  connection.watch('p', { kind: 'analysis', related_id: 's2' }, anotherAnalysis, vi.fn());
  await vi.advanceTimersByTimeAsync(0);
  sockets[0].ack();
  expect(anotherAnalysis).toHaveBeenCalledTimes(1);
  expect(firstAnalysis).toHaveBeenCalledTimes(1);
  expect(knowledge).toHaveBeenCalledTimes(1);

  stop();
  await vi.advanceTimersByTimeAsync(0);
  sockets[0].ack();
  expect(knowledge).toHaveBeenCalledTimes(1);
  expect(anotherAnalysis).toHaveBeenCalledTimes(1);
  sockets[0].receive({
    type: 'changed',
    id: 'after-reselection',
    project_id: 'p',
    kind: 'knowledge',
  });
  expect(knowledge).toHaveBeenCalledTimes(2);

  connection.refresh();
  await vi.advanceTimersByTimeAsync(0);
  sockets[0].ack();
  expect(knowledge).toHaveBeenCalledTimes(3);
  expect(anotherAnalysis).toHaveBeenCalledTimes(2);
  connection.close();
});

test('a watcher added after a selection was sent waits for its own acknowledgement', async () => {
  const { connection, sockets, access } = client();
  const knowledge = vi.fn();
  connection.watch('p', { kind: 'knowledge' }, knowledge, vi.fn());
  await vi.advanceTimersByTimeAsync(0);
  sockets[0].open();
  await vi.advanceTimersByTimeAsync(0);
  const other = vi.fn();
  const state = vi.fn();
  connection.watch('other', { kind: 'document' }, other, state);
  sockets[0].ack();
  expect(knowledge).toHaveBeenCalledTimes(1);
  expect(other).not.toHaveBeenCalled();
  expect(state).toHaveBeenLastCalledWith('connecting');
  expect(access).not.toHaveBeenCalledWith('other');
  await vi.advanceTimersByTimeAsync(0);
  sockets[0].ack([], { p: 'scope', other: 'other-scope' });
  expect(other).toHaveBeenCalledTimes(1);
  expect(state).toHaveBeenLastCalledWith('live');
  expect(knowledge).toHaveBeenCalledTimes(1);
  connection.close();
});

test('authority changes still reset the project and a restored topic takes a fresh snapshot', async () => {
  const { connection, sockets, access } = client();
  const changed = vi.fn();
  const state = vi.fn();
  connection.watch('p', { kind: 'document' }, changed, state);
  await vi.advanceTimersByTimeAsync(0);
  sockets[0].open();
  await vi.advanceTimersByTimeAsync(0);
  sockets[0].ack([{ project_id: 'p', topics: [{ kind: 'document', resource_id: '' }] }]);
  expect(changed).not.toHaveBeenCalled();
  connection.watch('p', { kind: 'question' }, vi.fn(), vi.fn());
  await vi.advanceTimersByTimeAsync(0);
  sockets[0].ack();
  expect(changed).toHaveBeenCalledTimes(1);
  expect(state).toHaveBeenLastCalledWith('live');
  access.mockReturnValue(true);
  connection.refresh();
  await vi.advanceTimersByTimeAsync(0);
  sockets[0].ack([], { p: 'new-authority' });
  expect(access).toHaveBeenLastCalledWith('p');
  expect(changed).toHaveBeenCalledTimes(1);
  connection.close();
});

test('a read started after the subscription notification is not cancelled by its delayed refresh', async () => {
  const queries = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  let resolve: (value: string) => void = () => {};
  const queryFn = vi.fn(
    () =>
      new Promise<string>((done) => {
        resolve = done;
      }),
  );
  const observer = new QueryObserver(queries, { queryKey: ['late'], queryFn, enabled: false });
  const stop = observer.subscribe(() => undefined);
  const changes = new ChangedQueries(queries);
  changes.changed(['late'], true);
  observer.setOptions({ queryKey: ['late'], queryFn, enabled: true });
  await vi.advanceTimersByTimeAsync(120);
  expect(queryFn).toHaveBeenCalledOnce();
  resolve('current');
  await vi.advanceTimersByTimeAsync(0);
  expect(queries.getQueryData(['late'])).toBe('current');
  changes.close();
  stop();
  queries.clear();
});
