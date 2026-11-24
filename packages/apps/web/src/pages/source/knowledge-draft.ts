import {
  decisionKey,
  proposalChoices,
  proposalFingerprint,
  proposalsOf,
  type Change,
  type KnowledgeSnapshot,
  type TermKnowledge,
} from '../../lib/knowledge';
import { nameKey, sameName } from './drafted-definitions';

// What a draft of knowledge changes is: the changes gathered, in order, and the knowledge
// version it was begun on. How it is kept and shared is DraftContext; this is what each
// step does to it.

export type SavedDraft = {
  /** The knowledge version the draft was begun on; null before it has a change. */
  base: number | null;
  changes: Change[];
  fingerprints?: Record<string, string>;
};

export const draftKey = (projectId: string) => `knoria:draft:${projectId}`;

export const emptyDraft = (): SavedDraft => ({ base: null, changes: [] });

/** What a change needs applied before it: a defined concept, the concepts it is made of, is
 * said a kind of or related to, the relations and named things it speaks of (by name). */
function needs(change: Change): string[] {
  if (change.kind !== 'term.add' || !change.term.structure) return [];
  const s = change.term.structure;
  return [
    ...(s.uses ?? []).map((n) => `term:${nameKey(n)}`),
    ...(s.broader ?? []).map((n) => `term:${nameKey(n)}`),
    ...(s.relations ?? []).flatMap((r) => [
      `relation:${nameKey(r.relation)}`,
      ...(r.target_kind === 'term' ? [`term:${nameKey(r.target)}`] : []),
      ...(r.target_kind === 'individual' ? [`individual:${nameKey(r.target)}`] : []),
      ...(r.target_kind === 'concept' ? [`concept:${nameKey(r.target)}`] : []),
    ]),
  ];
}

function gives(change: Change): string | null {
  if (change.kind === 'term.add') return `term:${nameKey(change.term.term)}`;
  if (change.kind === 'relation_type.add') return `relation:${nameKey(change.relation.name)}`;
  if (change.kind === 'individual.add') return `individual:${nameKey(change.individual.name)}`;
  if (change.kind === 'concept.add') return `concept:${nameKey(change.name)}`;
  return null;
}

/**
 * The changes with each after the ones it needs (`needs`), their order otherwise kept: one
 * defined again in its place that now is made of a concept drafted after it comes after that
 * one, so each is there when the next is applied (review N08). A cycle (refused when
 * applied) is left as it is.
 */
export function inDependencyOrder(changes: Change[]): Change[] {
  const by = new Map<string, number>();
  changes.forEach((c, i) => {
    const key = gives(c);
    if (key) by.set(key, i);
  });
  const out: Change[] = [];
  const placed = new Set<number>();
  const visiting = new Set<number>();
  const visit = (i: number) => {
    if (placed.has(i) || visiting.has(i)) return;
    visiting.add(i);
    for (const key of needs(changes[i])) {
      const j = by.get(key);
      if (j !== undefined && j !== i) visit(j);
    }
    visiting.delete(i);
    placed.add(i);
    out.push(changes[i]);
  };
  changes.forEach((_, i) => visit(i));
  return out;
}

function fingerprinted(draft: SavedDraft, fingerprints: Record<string, string>): SavedDraft {
  const plain: SavedDraft = { base: draft.base, changes: inDependencyOrder(draft.changes) };
  return Object.keys(fingerprints).length ? { ...plain, fingerprints } : plain;
}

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
      return fingerprinted(
        {
          base: saved.base ?? null,
          changes: saved.changes,
        },
        saved.fingerprints ?? {},
      );
  } catch {
    // An unreadable draft is none.
  }
  return emptyDraft();
}

/** The version is recorded once, with the draft's first change. */
export const beginOn = (draft: SavedDraft, version: number): SavedDraft =>
  draft.base === null ? { ...draft, base: version } : draft;

export function withChange(draft: SavedDraft, change: Change, fingerprint?: string): SavedDraft {
  const key = decisionKey(change);
  const fingerprints = { ...draft.fingerprints };
  if (key) {
    delete fingerprints[key];
    if (fingerprint) fingerprints[key] = fingerprint;
  }
  return fingerprinted(
    {
      ...draft,
      changes: [...draft.changes.filter((c) => !key || decisionKey(c) !== key), change],
    },
    fingerprints,
  );
}

/** The change at `index` replaced by `change`, in its place (its order kept), or by several
 * in turn (one replacing it after those it needs first); none there, the draft as it was. */
export function withChangeAt(
  draft: SavedDraft,
  index: number,
  change: Change | Change[],
): SavedDraft {
  const was = draft.changes[index];
  if (!was) return draft;
  const fingerprints = { ...draft.fingerprints };
  const key = decisionKey(was);
  if (key) delete fingerprints[key];
  return fingerprinted(
    { ...draft, changes: draft.changes.flatMap((c, i) => (i === index ? [change].flat() : [c])) },
    fingerprints,
  );
}

/** The latest version of the term `name` the draft holds (a `term.add` of it, defined or
 * defined again there), and where it is; none, undefined. */
export function draftedTerm(
  changes: Change[],
  name: string,
): { index: number; term: TermKnowledge } | undefined {
  for (let index = changes.length - 1; index >= 0; index--) {
    const change = changes[index];
    if (change.kind === 'term.add' && sameName(change.term.term, name))
      return { index, term: change.term };
  }
  return undefined;
}

export function withoutDecision(draft: SavedDraft, key: string): SavedDraft {
  const changes = draft.changes.filter((c) => decisionKey(c) !== key);
  const fingerprints = { ...draft.fingerprints };
  delete fingerprints[key];
  return changes.length ? fingerprinted({ ...draft, changes }, fingerprints) : emptyDraft();
}

/** A mutable proposal is approved only for the content the person actually selected. */
export function staleDecisions(draft: SavedDraft, snapshot: KnowledgeSnapshot): string[] {
  const proposals = new Map(
    proposalsOf(snapshot.tables, snapshot.metrics, snapshot.definition_pairs).map((p) => [
      decisionKey(proposalChoices(p).accept),
      proposalFingerprint(p),
    ]),
  );
  return draft.changes
    .filter((c) => {
      const key = decisionKey(c);
      if (!key) return false;
      const fingerprint = draft.fingerprints?.[key];
      return fingerprint ? proposals.get(key) !== fingerprint : c.kind.startsWith('proposal.');
    })
    .map((c) => decisionKey(c)!);
}

/** One change taken out; the last one taken out leaves no draft, nor its version. */
export function withoutChange(draft: SavedDraft, index: number): SavedDraft {
  const left = draft.changes.filter((_, i) => i !== index);
  const fingerprints = { ...draft.fingerprints };
  const key = draft.changes[index] ? decisionKey(draft.changes[index]) : null;
  if (key) delete fingerprints[key];
  return left.length ? fingerprinted({ ...draft, changes: left }, fingerprints) : emptyDraft();
}

/** Begun on another version than the one in force now: what it does is not what it did. */
export const movedOn = (base: number | null | undefined, version: number) =>
  base !== null && base !== undefined && base !== version;

/** The version a draft was begun on, as said: unknown (an old draft's) is a question mark. */
export const baseShown = (base: number) => (base > 0 ? `v${base}` : '?');

/** Whether this very change is in the draft already. */
export const isQueued = (changes: Change[], change: Change) =>
  changes.some((c) => JSON.stringify(c) === JSON.stringify(change));
