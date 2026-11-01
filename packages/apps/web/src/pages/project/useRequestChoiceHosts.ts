import { useCallback, useRef, useState } from 'react';

/** Stable portal targets keep each request's choice drafts beside its original question. */
export function useRequestChoiceHosts() {
  const [hosts, setHosts] = useState<ReadonlyMap<string, HTMLDivElement>>(() => new Map());
  const refs = useRef(new Map<string, (host: HTMLDivElement | null) => void>());
  const refFor = useCallback((id: string) => {
    let callback = refs.current.get(id);
    if (!callback) {
      callback = (host: HTMLDivElement | null) => {
        setHosts((previous) => {
          if (host ? previous.get(id) === host : !previous.has(id)) return previous;
          const next = new Map(previous);
          if (host) next.set(id, host);
          else next.delete(id);
          return next;
        });
      };
      refs.current.set(id, callback);
    }
    return callback;
  }, []);
  return { hosts, refFor };
}
