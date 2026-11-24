import { createContext, useContext, useEffect, useState, type ReactNode } from 'react';
import type { Change } from '../../lib/knowledge';
import {
  beginOn,
  draftKey,
  emptyDraft,
  parseSavedDraft,
  withChange,
  withChangeAt,
  withoutChange,
  withoutDecision,
  type SavedDraft,
} from './knowledge-draft';

/**
 * Edits gather in a draft while one looks around the knowledge; nothing changes until
 * the draft is reviewed and applied (an editor) or sent as a proposal (a viewer).
 */
export type Draft = {
  /** The project the draft's changes are for. */
  projectId?: string;
  changes: Change[];
  canApply: boolean;
  /** The knowledge version the draft was begun on; null before it has a change. */
  base: number | null;
  /** Records the version the draft is begun on (once, with its first change). */
  begin: (version: number) => void;
  add: (change: Change, fingerprint?: string) => void;
  /** The change at `index` replaced by `change`, in its place (a later version of it), or by
   * several in turn (those it needs first, then it). */
  replace: (index: number, change: Change | Change[]) => void;
  fingerprints?: Record<string, string>;
  removeDecision: (key: string) => void;
  remove: (index: number) => void;
  clear: () => void;
};

const DraftContext = createContext<Draft | null>(null);

export function useDraft(): Draft | null {
  return useContext(DraftContext);
}

/** The draft kept for a project; storage refused is none kept. */
function savedDraft(projectId: string): SavedDraft {
  try {
    return parseSavedDraft(localStorage.getItem(draftKey(projectId)));
  } catch {
    return emptyDraft();
  }
}

/**
 * The draft outlives the window: closing the knowledge view, or reloading the page,
 * keeps what one gathered until it is applied, sent or cleared.
 */
export function DraftProvider({
  projectId,
  canApply,
  children,
}: {
  projectId: string;
  canApply: boolean;
  children: ReactNode;
}) {
  const [draft, setDraft] = useState<SavedDraft>(() => savedDraft(projectId));
  const { changes, base } = draft;
  useEffect(() => {
    try {
      if (changes.length) localStorage.setItem(draftKey(projectId), JSON.stringify(draft));
      else localStorage.removeItem(draftKey(projectId));
    } catch {
      /* A blocked local store still permits this session's draft. */
    }
  }, [projectId, changes, draft]);
  return (
    <DraftContext.Provider
      value={{
        projectId,
        changes,
        canApply,
        base,
        fingerprints: draft.fingerprints,
        begin: (version) => setDraft((d) => beginOn(d, version)),
        add: (change, fingerprint) => setDraft((d) => withChange(d, change, fingerprint)),
        replace: (index, change) => setDraft((d) => withChangeAt(d, index, change)),
        removeDecision: (key) => setDraft((d) => withoutDecision(d, key)),
        remove: (index) => setDraft((d) => withoutChange(d, index)),
        clear: () => setDraft(emptyDraft()),
      }}
    >
      {children}
    </DraftContext.Provider>
  );
}
