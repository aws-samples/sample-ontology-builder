import { useState, type SetStateAction } from 'react';
import { useSearchParams } from 'react-router';

/**
 * The project's window as part of the page's address: which view it shows (?open=),
 * the source (&source=) and the knowledge version (&version=). A link opens the same
 * window, and back and forward move through the windows opened, as through pages.
 * The address is where these are read from; what only this visit holds (where the
 * window grew from, a focus inside it) is kept beside it.
 */
export type InUrl = { selected?: string; sourceId?: string; knowledgeVersion?: number };

const KEYS = { selected: 'open', sourceId: 'source', knowledgeVersion: 'version' } as const;
// An open window with no view chosen yet: its directory.
const DIRECTORY = 'directory';

/** The address that opens a window: a link to it, from anywhere on the project page. */
export function windowSearch(at: InUrl): string {
  const found = new URLSearchParams();
  for (const [field, key] of Object.entries(KEYS)) {
    const given = at[field as keyof InUrl];
    if (given !== undefined) found.set(key, String(given));
  }
  return `?${found}`;
}

export function useWindowInUrl<T extends InUrl>(
  views: readonly string[],
  blank: () => Omit<T, keyof InUrl>,
): [T | null, (next: SetStateAction<T | null>) => void] {
  const [params, setParams] = useSearchParams();
  const [beside, setBeside] = useState<Omit<T, keyof InUrl>>(blank);

  const open = params.get(KEYS.selected);
  const version = Number(params.get(KEYS.knowledgeVersion));
  const window: T | null =
    open && (open === DIRECTORY || views.includes(open))
      ? ({
          ...beside,
          selected: open === DIRECTORY ? undefined : open,
          sourceId: params.get(KEYS.sourceId) ?? undefined,
          knowledgeVersion: Number.isInteger(version) && version > 0 ? version : undefined,
        } as T)
      : null;

  const set = (next: SetStateAction<T | null>) => {
    const value = typeof next === 'function' ? next(window) : next;
    if (value) {
      const rest = Object.fromEntries(Object.entries(value).filter(([k]) => !(k in KEYS)));
      setBeside(rest as Omit<T, keyof InUrl>);
    }
    setParams(
      (previous) => {
        const found = new URLSearchParams(previous);
        for (const [field, key] of Object.entries(KEYS)) {
          const given =
            field === 'selected' && value && !value.selected
              ? DIRECTORY
              : value?.[field as keyof InUrl];
          if (given === undefined || given === null) found.delete(key);
          else found.set(key, String(given));
        }
        return found;
      },
      // Moving inside an open window replaces the entry; opening or closing adds one.
      { replace: Boolean(window) && Boolean(value) },
    );
  };
  return [window, set];
}
