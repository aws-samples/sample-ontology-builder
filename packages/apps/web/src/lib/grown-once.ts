import { useEffect, useState } from 'react';

// The graphs that have already grown into view in this tab, by what they hold.
const grown = new Set<string>();

/**
 * Whether a graph should be drawn already grown: it grew into view once in this tab,
 * holding the same nodes (`key`). A graph grows in the first time it is shown, and again
 * only when what it holds has changed, so drawing it again (a deck read again, a window
 * opened again) does not replay its growth.
 */
export function useGrownOnce(key: string): boolean {
  const [seen, setSeen] = useState(() => ({ key, before: grown.has(key) }));
  if (seen.key !== key) setSeen({ key, before: grown.has(key) });
  useEffect(() => {
    grown.add(key);
  }, [key]);
  return seen.key === key ? seen.before : grown.has(key);
}

/** The key of a graph by the nodes it holds. */
export const grownKey = (ids: Iterable<string>) => [...ids].join('|');
