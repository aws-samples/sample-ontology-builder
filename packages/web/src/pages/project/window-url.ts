import { useCallback, useEffect, useRef, useState, type SetStateAction } from 'react';
import { useSearchParams } from 'react-router';

/**
 * The project's window as part of the page's address: which view it shows (?open=),
 * the source (&source=) and the knowledge version (&version=). A link opens the same
 * window, and back and forward move through the windows opened, as through pages.
 * What only this visit holds (where the window grew from, a focus inside it) stays in
 * the state beside it.
 */
export type InUrl = { selected?: string; sourceId?: string; knowledgeVersion?: number };

const KEYS = { selected: 'open', sourceId: 'source', knowledgeVersion: 'version' } as const;
// An open window with no view chosen yet: its directory.
const DIRECTORY = 'directory';

export function useWindowInUrl<T extends InUrl>(
  views: readonly string[],
  blank: () => Omit<T, keyof InUrl>,
): [T | null, (next: SetStateAction<T | null>) => void] {
  const [params, setParams] = useSearchParams();
  const read = useCallback((): InUrl | null => {
    const open = params.get(KEYS.selected);
    if (!open || (open !== DIRECTORY && !views.includes(open))) return null;
    const selected = open === DIRECTORY ? undefined : open;
    const version = Number(params.get(KEYS.knowledgeVersion));
    return {
      selected,
      sourceId: params.get(KEYS.sourceId) ?? undefined,
      knowledgeVersion: Number.isInteger(version) && version > 0 ? version : undefined,
    };
  }, [params, views]);
  const [state, setState] = useState<T | null>(() => {
    const found = read();
    return found ? ({ ...blank(), ...found } as T) : null;
  });

  // Back and forward: the address says which window is open.
  useEffect(() => {
    const found = read();
    setState((current) => {
      if (!found) return null;
      if (
        current &&
        current.selected === found.selected &&
        current.sourceId === found.sourceId &&
        current.knowledgeVersion === found.knowledgeVersion
      ) {
        return current;
      }
      return { ...(current ?? blank()), ...found } as T;
    });
  }, [read, blank]);

  // The window as last set, for a change made from it (an updater) without a side effect
  // inside React's own updater.
  const latest = useRef(state);
  latest.current = state;
  const set = useCallback(
    (next: SetStateAction<T | null>) => {
      const current = latest.current;
      const value = typeof next === 'function' ? next(current) : next;
      latest.current = value;
      setState(value);
      setParams(
        (previous) => {
          const params = new URLSearchParams(previous);
          for (const [field, key] of Object.entries(KEYS)) {
            const given =
              field === 'selected' && value && !value.selected
                ? DIRECTORY
                : value?.[field as keyof InUrl];
            if (given === undefined || given === null) params.delete(key);
            else params.set(key, String(given));
          }
          return params;
        },
        // Moving inside an open window replaces the entry; opening or closing adds one.
        { replace: Boolean(current) && Boolean(value) },
      );
    },
    [setParams],
  );
  return [state, set];
}
