import { useSyncExternalStore } from 'react';

/**
 * What the answer pointed at in the thread was counted from (its tables), lit in the
 * knowledge beside it. Kept outside React state: pointing at an answer re-renders the one
 * picture that lights it, not the page (every card, every result table, the panel).
 */
let traced: Set<string> | null = null;
const listeners = new Set<() => void>();

export function setAnswerTrace(tables: Set<string> | null) {
  const same =
    tables === traced ||
    (tables && traced && tables.size === traced.size && [...tables].every((t) => traced!.has(t)));
  if (same) return;
  traced = tables;
  listeners.forEach((listen) => listen());
}

const subscribe = (listen: () => void) => {
  listeners.add(listen);
  return () => listeners.delete(listen);
};

export const useAnswerTrace = () => useSyncExternalStore(subscribe, () => traced);
