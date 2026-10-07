import type { Change } from '../../lib/knowledge';

// What a draft of knowledge changes is: the changes gathered, in order, and the knowledge
// version it was begun on. How it is kept and shared is DraftContext; this is what each
// step does to it.

export type SavedDraft = {
  /** The knowledge version the draft was begun on; null before it has a change. */
  base: number | null;
  changes: Change[];
};

export const draftKey = (projectId: string) => `knoria:draft:${projectId}`;

export const emptyDraft = (): SavedDraft => ({ base: null, changes: [] });

/**
 * The draft as it was kept, with the version it was begun on. A draft kept before the
 * version was kept (a bare list) has no known base: it is shown as begun on another
 * version, so it is looked at again before it is applied. Unreadable, it is none.
 */
export function parseSavedDraft(kept: string | null): SavedDraft {
  try {
    const saved = JSON.parse(kept ?? 'null');
    if (Array.isArray(saved)) return { base: -1, changes: saved };
    if (saved && Array.isArray(saved.changes))
      return { base: saved.base ?? null, changes: saved.changes };
  } catch {
    // An unreadable draft is none.
  }
  return emptyDraft();
}

/** The version is recorded once, with the draft's first change. */
export const beginOn = (draft: SavedDraft, version: number): SavedDraft =>
  draft.base === null ? { ...draft, base: version } : draft;

export const withChange = (draft: SavedDraft, change: Change): SavedDraft => ({
  ...draft,
  changes: [...draft.changes, change],
});

/** One change taken out; the last one taken out leaves no draft, nor its version. */
export function withoutChange(draft: SavedDraft, index: number): SavedDraft {
  const left = draft.changes.filter((_, i) => i !== index);
  return left.length ? { ...draft, changes: left } : emptyDraft();
}

/** Begun on another version than the one in force now: what it does is not what it did. */
export const movedOn = (base: number | null | undefined, version: number) =>
  base !== null && base !== undefined && base !== version;

/** The version a draft was begun on, as said: unknown (an old draft's) is a question mark. */
export const baseShown = (base: number) => (base > 0 ? `v${base}` : '?');

/** Whether this very change is in the draft already. */
export const isQueued = (changes: Change[], change: Change) =>
  changes.some((c) => JSON.stringify(c) === JSON.stringify(change));
