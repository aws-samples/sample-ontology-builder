import { ApiError, request } from './api';

export type RealtimeKind =
  | 'analysis'
  | 'analysis_progress'
  | 'source'
  | 'document'
  | 'document_collection'
  | 'question'
  | 'agent_turn'
  | 'knowledge_chat'
  | 'evaluation'
  | 'evaluation_import'
  | 'source_context'
  | 'upload'
  | 'knowledge'
  | 'access';
export type Topic = {
  kind: RealtimeKind;
  resource_id?: string;
  /** Filtered here on delivery only (a run's source, a draft's source); never subscribed.
   * A change that names no relation is delivered to every related watcher. */
  related_id?: string;
};
export type LiveState = 'off' | 'connecting' | 'live' | 'recovering' | 'denied';
type Ticket = { url: string; ticket: string; expires_at: number };
type Watcher = {
  project: string;
  topic: Topic;
  changed: () => void;
  state: (state: LiveState) => void;
};
type Selection = { project_id: string; topics: Topic[] };
const PROTOCOL = 'knoria.progress.v1';
const identity = (project: string, topic: Topic) =>
  JSON.stringify([project, topic.kind, topic.resource_id ?? '']);
let enabled = false;

export function setRealtimeEnabled(value: boolean) {
  enabled = value;
}

/** One authenticated connection per mounted app, multiplexing every interested query. */
export class RealtimeClient {
  private watchers = new Set<Watcher>();
  private socket: WebSocket | null = null;
  private generation = 0;
  private revision = 0;
  private acknowledged = 0;
  private attempts = 0;
  private connecting = false;
  private stopped = false;
  private retry: ReturnType<typeof setTimeout> | undefined;
  private update: ReturnType<typeof setTimeout> | undefined;
  private heartbeat: ReturnType<typeof setInterval> | undefined;
  private renew: ReturnType<typeof setTimeout> | undefined;
  private pendingPong = false;
  private seen = new Set<string>();
  private denied = new Set<string>();
  private grants = new Map<string, string>();
  // Existing topics stay subscribed while the server atomically replaces a selection.
  // Only newly durable watchers need a snapshot when another panel mounts.
  private subscribedWatchers = new Set<Watcher>();
  private selectionWatchers = new Set<Watcher>();
  private refreshOnAck = false;

  constructor(
    private accessChanged: (project: string) => boolean | void,
    private active = enabled,
    private mint: () => Promise<Ticket> = () => request('/realtime/ticket', { method: 'POST' }),
    private open: (url: string, protocols: string[]) => WebSocket = (url, protocols) =>
      new WebSocket(url, protocols),
  ) {}

  /** Whether first reads need a subscription authority before they start. */
  get enabled(): boolean {
    return this.active;
  }

  watch(project: string, topic: Topic, changed: () => void, state: Watcher['state']): () => void {
    const watcher = { project, topic, changed, state };
    this.watchers.add(watcher);
    state(this.active ? 'connecting' : 'off');
    if (this.active && !this.stopped) {
      if (this.socket?.readyState === WebSocket.OPEN) this.scheduleSelection();
      else void this.connect();
    }
    return () => {
      this.watchers.delete(watcher);
      this.subscribedWatchers.delete(watcher);
      if (!this.watchers.size) this.disconnect();
      else this.scheduleSelection();
    };
  }

  private setState(state: LiveState) {
    for (const watcher of this.watchers) watcher.state(state);
  }

  private selection(): Selection[] {
    const projects = new Map<string, Map<string, Topic>>();
    for (const watcher of this.watchers) {
      const topics = projects.get(watcher.project) ?? new Map<string, Topic>();
      // A kind is subscribed once per project; individual resources are filtered on
      // delivery below. Even hundreds of table/question observers make a small request.
      topics.set(watcher.topic.kind, { kind: watcher.topic.kind, resource_id: '' });
      projects.set(watcher.project, topics);
    }
    return [...projects].map(([project_id, topics]) => ({
      project_id,
      topics: [...topics.values()].map((t) => ({ ...t, resource_id: t.resource_id ?? '' })),
    }));
  }

  private scheduleSelection() {
    if (this.update !== undefined || !this.active || this.stopped) return;
    this.update = setTimeout(() => {
      this.update = undefined;
      if (this.socket?.readyState !== WebSocket.OPEN) return;
      this.selectionWatchers = new Set(this.watchers);
      const body = JSON.stringify({
        action: 'subscribe',
        revision: ++this.revision,
        subscriptions: this.selection(),
      });
      if (new TextEncoder().encode(body).length > 8192) {
        // Keep REST recovery available; never silently omit part of a subscription.
        this.disconnect();
        this.setState('recovering');
        return;
      }
      this.socket.send(body);
      clearTimeout(this.retry);
      this.retry = setTimeout(() => {
        this.retry = undefined;
        if (this.acknowledged !== this.revision) this.socket?.close();
      }, 10_000);
    }, 0);
  }

  private async connect() {
    if (this.connecting || this.socket || this.retry || !this.watchers.size || this.stopped) return;
    this.connecting = true;
    const generation = ++this.generation;
    try {
      const ticket = await this.mint();
      if (generation !== this.generation || this.stopped || !this.watchers.size) return;
      if (
        typeof ticket.url !== 'string' ||
        typeof ticket.ticket !== 'string' ||
        !ticket.ticket.startsWith('ticket.') ||
        !Number.isFinite(ticket.expires_at) ||
        ticket.expires_at * 1000 <= Date.now()
      )
        throw new Error('realtime ticket');
      const url = new URL(ticket.url, window.location.href);
      if (ticket.url.startsWith('/')) {
        if (url.origin !== window.location.origin) throw new Error('realtime origin');
        url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
      } else if (url.protocol !== 'wss:') {
        throw new Error('realtime protocol');
      }
      const socket = this.open(url.toString(), [PROTOCOL, ticket.ticket]);
      this.socket = socket;
      this.acknowledged = 0;
      this.revision = 0;
      this.denied.clear();
      socket.onopen = () => {
        if (this.socket !== socket) return;
        this.scheduleSelection();
        this.pendingPong = false;
        this.heartbeat = setInterval(() => {
          if (this.pendingPong) {
            socket.close();
            return;
          }
          this.pendingPong = true;
          socket.send('{"action":"ping"}');
        }, 25_000);
      };
      socket.onmessage = (event) => {
        if (this.socket !== socket) return;
        this.receive(event.data);
      };
      socket.onerror = () => socket.close();
      socket.onclose = () => {
        if (this.socket !== socket) return;
        this.clearConnection();
        this.setState('recovering');
        this.reconnect();
      };
      // Refresh the short-lived authority through the ordinary authenticated API.
      const remaining = ticket.expires_at * 1000 - Date.now();
      this.renew = setTimeout(
        () => socket.close(),
        Math.max(1000, remaining > 60_000 ? remaining - 30_000 : remaining * 0.8),
      );
      // A handshake/subscribe that never completes cannot disable REST recovery.
      this.retry = setTimeout(() => {
        this.retry = undefined;
        if (!this.acknowledged) socket.close();
      }, 10_000);
    } catch (error) {
      if (generation !== this.generation || this.stopped) return;
      this.setState('recovering');
      if (!(error instanceof ApiError && error.status === 401)) this.reconnect();
    } finally {
      if (generation === this.generation) this.connecting = false;
    }
  }

  private receive(raw: unknown) {
    if (typeof raw !== 'string' || raw.length > 24_000) return;
    let message: Record<string, unknown>;
    try {
      message = JSON.parse(raw);
    } catch {
      return;
    }
    if (!message || typeof message !== 'object') return;
    if (message.type === 'pong') {
      this.pendingPong = false;
      return;
    }
    if (message.type === 'subscribed') {
      if (message.revision !== this.revision || !this.revision) return;
      const acknowledged = [...this.selectionWatchers].filter((w) => this.watchers.has(w));
      const previouslyDenied = new Set(acknowledged.filter((w) => this.refused(w)));
      const refresh = this.refreshOnAck;
      this.refreshOnAck = false;
      this.acknowledged = this.revision;
      this.attempts = 0;
      clearTimeout(this.retry);
      this.retry = undefined;
      this.denied.clear();
      if (Array.isArray(message.rejected)) {
        for (const sub of message.rejected as Selection[]) {
          if (typeof sub.project_id !== 'string' || !Array.isArray(sub.topics)) continue;
          for (const topic of sub.topics) this.denied.add(identity(sub.project_id, topic));
        }
      }
      const grants =
        message.grants && typeof message.grants === 'object'
          ? (message.grants as Record<string, unknown>)
          : {};
      const reset = new Set<string>();
      for (const project of new Set(acknowledged.map((w) => w.project))) {
        const grant =
          typeof grants[project] === 'string'
            ? (grants[project] as string)
            : `connection:${this.generation}`;
        // A role/scope change while disconnected may have no event to replay.
        // First authority, too: clear any reads begun before that authority was known.
        if (this.grants.get(project) !== grant) {
          this.grants.set(project, grant);
          if (this.accessChanged(project) === true) reset.add(project);
        }
      }
      for (const watcher of acknowledged) {
        const refused = this.refused(watcher);
        watcher.state(refused ? 'denied' : 'live');
        // Reconnect, explicit refresh, new authority, and newly durable watchers
        // still reread. An unrelated panel leaves existing reads in flight.
        if (
          !refused &&
          !reset.has(watcher.project) &&
          (refresh || !this.subscribedWatchers.has(watcher) || previouslyDenied.has(watcher))
        )
          watcher.changed();
        this.subscribedWatchers.add(watcher);
      }
      return;
    }
    if (message.type === 'access_changed') {
      this.setState('recovering');
      const project = typeof message.project_id === 'string' ? message.project_id : '';
      for (const id of new Set([...this.watchers].map((w) => w.project))) {
        if (!project || project === id) this.accessChanged(id);
      }
      this.socket?.close();
      return;
    }
    if (message.type === 'error') {
      this.socket?.close();
      return;
    }
    // Pre-ack events are covered by the mandatory snapshot after the acknowledgement.
    if (!this.acknowledged) return;
    if (message.type === 'resync') {
      for (const watcher of this.watchers) {
        if (!message.project_id || watcher.project === message.project_id) watcher.changed();
      }
      return;
    }
    if (message.type !== 'changed' || typeof message.id !== 'string' || this.seen.has(message.id))
      return;
    this.seen.add(message.id);
    if (this.seen.size > 2048) this.seen.delete(this.seen.values().next().value!);
    for (const watcher of this.watchers) {
      if (
        watcher.project === message.project_id &&
        watcher.topic.kind === message.kind &&
        (!watcher.topic.resource_id || watcher.topic.resource_id === message.resource_id) &&
        // A change that names no relation may be any of them (a local store's counter).
        (!watcher.topic.related_id ||
          !message.related_id ||
          watcher.topic.related_id === message.related_id) &&
        !this.refused(watcher)
      )
        watcher.changed();
    }
  }

  private refused(watcher: Watcher) {
    return (
      this.denied.has(identity(watcher.project, watcher.topic)) ||
      this.denied.has(identity(watcher.project, { kind: watcher.topic.kind }))
    );
  }

  refresh() {
    if (!this.active || this.stopped || !this.watchers.size) return;
    if (this.socket?.readyState === WebSocket.OPEN) {
      this.refreshOnAck = true;
      this.scheduleSelection();
    } else if (!this.socket) {
      clearTimeout(this.retry);
      this.retry = undefined;
      void this.connect();
    }
  }

  private reconnect() {
    if (this.retry || this.stopped || !this.watchers.size) return;
    const delay = Math.min(30_000, 500 * 2 ** Math.min(this.attempts++, 6));
    this.retry = setTimeout(
      () => {
        this.retry = undefined;
        void this.connect();
      },
      delay * (0.75 + Math.random() * 0.5),
    );
  }

  private clearConnection() {
    clearInterval(this.heartbeat);
    clearTimeout(this.renew);
    clearTimeout(this.retry);
    clearTimeout(this.update);
    this.heartbeat = this.renew = this.retry = this.update = undefined;
    this.socket = null;
    this.acknowledged = 0;
    this.subscribedWatchers.clear();
    this.selectionWatchers.clear();
    this.refreshOnAck = false;
  }

  private disconnect() {
    this.generation++;
    this.connecting = false;
    const socket = this.socket;
    this.clearConnection();
    socket?.close();
  }

  start() {
    this.stopped = false;
    if (this.active) void this.connect();
  }

  close() {
    this.stopped = true;
    this.disconnect();
    this.watchers.clear();
    this.seen.clear();
    this.grants.clear();
  }
}

/** A long silence still reconciles worker deadlines and missed delivery, even when connected. */
export function liveInterval(
  state: LiveState,
  running: boolean,
  fallback: number | false,
): number | false {
  if (state === 'denied') return false;
  if (state === 'live') return running ? 60_000 : false;
  return state === 'recovering' && fallback !== false ? Math.max(2000, fallback) : fallback;
}

/** One state for a reader watching several topics: live only when every one of them is. */
export function combineLive(states: LiveState[]): LiveState {
  if (!states.length) return 'off';
  if (states.every((s) => s === 'live')) return 'live';
  if (states.every((s) => s === 'denied')) return 'denied';
  if (states.every((s) => s === 'off')) return 'off';
  if (states.includes('connecting') && states.every((s) => s === 'connecting' || s === 'live'))
    return 'connecting';
  return 'recovering';
}

/** Waits of a loop outside React (a preview being prepared), on one watch for all of them. */
export type ChangeObserver = {
  /** A change, or the fallback interval (the slower recovery one while live). */
  wait: (fallback: number, signal: AbortSignal) => Promise<void>;
  stop: () => void;
};

export function observeChanges(
  client: RealtimeClient | null,
  project: string,
  topic: Topic,
): ChangeObserver {
  let state: LiveState = 'off';
  // A change before a wait is not lost: the next wait returns at once.
  let dirty = false;
  let wake: (() => void) | undefined;
  const stop = client?.watch(
    project,
    topic,
    () => {
      dirty = true;
      wake?.();
    },
    (next) => {
      state = next;
    },
  );
  return {
    wait: (fallback, signal) =>
      new Promise<void>((resolve, reject) => {
        if (signal.aborted) {
          reject(new DOMException('Aborted', 'AbortError'));
          return;
        }
        if (dirty) {
          dirty = false;
          resolve();
          return;
        }
        // A refused subscription keeps the plain interval: the read itself may be allowed.
        const delay = liveInterval(state === 'denied' ? 'off' : state, true, fallback) || fallback;
        const done = () => {
          clearTimeout(timer);
          signal.removeEventListener('abort', abort);
          wake = undefined;
          dirty = false;
        };
        const abort = () => {
          done();
          reject(new DOMException('Aborted', 'AbortError'));
        };
        const timer = setTimeout(() => {
          done();
          resolve();
        }, delay);
        wake = () => {
          done();
          resolve();
        };
        signal.addEventListener('abort', abort, { once: true });
      }),
    stop: () => {
      wake = undefined;
      stop?.();
    },
  };
}
