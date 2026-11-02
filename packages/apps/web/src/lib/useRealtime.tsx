import { useQueryClient, type QueryClient, type QueryKey } from '@tanstack/react-query';
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react';
import { keys } from './query-keys';
import {
  combineLive,
  observeChanges,
  RealtimeClient,
  type ChangeObserver,
  type LiveState,
  type RealtimeKind,
  type Topic,
} from './realtime';

/** Coalesce bursts, but always reread if a change arrives while a previous read is in flight. */
export class ChangedQueries {
  private pending = new Map<
    string,
    {
      key: QueryKey;
      exact: boolean;
      dirty: boolean;
      running: boolean;
      reads: Map<string, Promise<unknown> | undefined>;
    }
  >();
  private timer: ReturnType<typeof setTimeout> | undefined;
  private closed = false;
  private generation = 0;

  constructor(private queries: QueryClient) {}

  changed(key: QueryKey, exact: boolean) {
    if (this.closed) return;
    const id = JSON.stringify([key, exact]);
    const pending = this.pending.get(id);
    const reads = new Map(
      this.queries
        .getQueryCache()
        .findAll({ queryKey: key, exact })
        .map((query) => [query.queryHash, query.promise]),
    );
    if (pending) {
      pending.dirty = true;
      pending.reads = reads;
    } else this.pending.set(id, { key, exact, dirty: true, running: false, reads });
    this.schedule();
  }

  private schedule() {
    if (this.timer || this.closed) return;
    this.timer = setTimeout(() => {
      this.timer = undefined;
      for (const [id, entry] of this.pending) {
        if (entry.running || !entry.dirty) continue;
        entry.dirty = false;
        entry.running = true;
        const generation = this.generation;
        void (async () => {
          try {
            // Only a read already present when the notification arrived can be old.
            // A query enabled by that same subscription acknowledgement starts after
            // it, and must not be cancelled again by this coalescing timer.
            const reads = entry.reads;
            await Promise.all(
              this.queries
                .getQueryCache()
                .findAll({ queryKey: entry.key, exact: entry.exact })
                .map(async (query) => {
                  const predates = () =>
                    !query.promise || query.promise === reads.get(query.queryHash);
                  if (!predates()) return;
                  const target = { queryKey: query.queryKey, exact: true };
                  await this.queries.cancelQueries(target);
                  if (!this.closed && generation === this.generation && predates())
                    await this.queries.invalidateQueries(target);
                }),
            );
          } finally {
            if (generation === this.generation) {
              entry.running = false;
              if (entry.dirty && !this.closed) this.schedule();
              else this.pending.delete(id);
            }
          }
        })();
      }
    }, 120);
  }

  start() {
    this.closed = false;
  }

  close() {
    this.closed = true;
    this.generation++;
    clearTimeout(this.timer);
    this.timer = undefined;
    this.pending.clear();
  }
}

type Realtime = { connection: RealtimeClient; queries: ChangedQueries };
const Context = createContext<Realtime | null>(null);
const AccessEpochs = createContext<Record<string, number>>({});

/** Choices and opened evidence belong to the authority under which they were read. */
export function useProjectAccessEpoch(project: string): number {
  return useContext(AccessEpochs)[project] ?? 0;
}

export function RealtimeProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [accessEpochs, setAccessEpochs] = useState<Record<string, number>>({});
  const realtime = useMemo(() => {
    const connection = new RealtimeClient((project) => {
      setAccessEpochs((previous) => ({ ...previous, [project]: (previous[project] ?? 0) + 1 }));
      // Prefilled review groups would restore their old preview on reset. Their
      // authority-keyed screen remounts, so remove those reads before it reads again.
      queryClient.removeQueries({
        queryKey: keys.project(project),
        predicate: (query) => query.meta?.discardOnAccessChange === true,
      });
      // Reset removes cached scoped results immediately and cancels earlier reads.
      void queryClient.resetQueries({ queryKey: keys.project(project) });
      void queryClient.invalidateQueries({ queryKey: keys.projects });
      return true;
    });
    const queries = new ChangedQueries(queryClient);
    return { connection, queries };
  }, [queryClient]);
  useEffect(() => {
    const { connection, queries } = realtime;
    connection.start();
    queries.start();
    const refresh = () => {
      if (!document.hidden) connection.refresh();
    };
    window.addEventListener('online', refresh);
    document.addEventListener('visibilitychange', refresh);
    return () => {
      window.removeEventListener('online', refresh);
      document.removeEventListener('visibilitychange', refresh);
      connection.close();
      queries.close();
    };
  }, [realtime]);
  return (
    <Context.Provider value={realtime}>
      <AccessEpochs.Provider value={accessEpochs}>{children}</AccessEpochs.Provider>
    </Context.Provider>
  );
}

/** The query retains its REST function, errors and fallback while the transport reconnects. */
export function useRealtimeQuery(
  project: string,
  kind: RealtimeKind,
  key: QueryKey,
  resourceId = '',
  enabled = true,
  exact = true,
  /** Only changes related to this (an analysis run's source), filtered on delivery. */
  relatedId = '',
): LiveState {
  const realtime = useContext(Context);
  const stableKey = JSON.stringify(key);
  const subscription = JSON.stringify([
    project,
    kind,
    stableKey,
    resourceId,
    enabled,
    exact,
    relatedId,
  ]);
  const initial: LiveState =
    enabled && project && realtime?.connection.enabled ? 'connecting' : 'off';
  const [held, setHeld] = useState<{ subscription: string; state: LiveState }>({
    subscription,
    state: initial,
  });
  if (held.subscription !== subscription) setHeld({ subscription, state: initial });
  const state = held.subscription === subscription ? held.state : initial;
  useEffect(() => {
    if (!realtime || !enabled || !project) return;
    const queryKey = JSON.parse(stableKey) as QueryKey;
    return realtime.connection.watch(
      project,
      { kind, resource_id: resourceId, related_id: relatedId },
      () => realtime.queries.changed(queryKey, exact),
      (state) =>
        setHeld((previous) =>
          previous.subscription === subscription && previous.state !== state
            ? { subscription, state }
            : previous,
        ),
    );
  }, [realtime, project, kind, stableKey, resourceId, enabled, exact, relatedId, subscription]);
  return enabled && realtime ? state : 'off';
}

/** A variable number of running jobs, each refreshing only its own result query. */
export function useRealtimeQueries(
  project: string,
  kind: RealtimeKind,
  entries: { resourceId?: string; relatedId?: string; key: QueryKey }[],
): LiveState {
  const realtime = useContext(Context);
  const signature = JSON.stringify(entries);
  const subscription = JSON.stringify([project, kind, signature]);
  const initial: LiveState =
    project && entries.length && realtime?.connection.enabled ? 'connecting' : 'off';
  const [held, setHeld] = useState<{ subscription: string; state: LiveState }>({
    subscription,
    state: initial,
  });
  if (held.subscription !== subscription) setHeld({ subscription, state: initial });
  const state = held.subscription === subscription ? held.state : initial;
  useEffect(() => {
    const current = JSON.parse(signature) as {
      resourceId?: string;
      relatedId?: string;
      key: QueryKey;
    }[];
    if (!realtime || !project || !current.length) return;
    let active = true;
    const states = current.map((): LiveState => 'connecting');
    const stops = current.map((entry, index) =>
      realtime.connection.watch(
        project,
        { kind, resource_id: entry.resourceId ?? '', related_id: entry.relatedId ?? '' },
        () => realtime.queries.changed(entry.key, true),
        (next) => {
          if (!active) return;
          states[index] = next;
          const state = combineLive(states);
          setHeld((previous) =>
            previous.subscription === subscription && previous.state !== state
              ? { subscription, state }
              : previous,
          );
        },
      ),
    );
    return () => {
      active = false;
      for (const stop of stops) stop();
    };
  }, [realtime, project, kind, signature, subscription]);
  return realtime && entries.length ? state : 'off';
}

/** For a loop outside a query (a JSON file being prepared): one watch across its waits. */
export function useChangeObserver(): (project: string, topic: Topic) => ChangeObserver {
  const realtime = useContext(Context);
  return useCallback(
    (project, topic) => observeChanges(realtime?.connection ?? null, project, topic),
    [realtime],
  );
}
