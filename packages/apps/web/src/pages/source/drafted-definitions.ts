import type { Change, ItemRef, RelationType, TermKnowledge } from '../../lib/knowledge';

/** A name as two are compared: trimmed and in one case, as the server's are (a TermAdd
 * casefolds, concept_definitions matches words so): "VIP" and "vip " are one name. */
export const nameKey = (name: string) => name.trim().toLowerCase();

export const sameName = (a: string, b: string) => nameKey(a) === nameKey(b);

/** The term of `terms` a word names: by its name, else by one of its other words. */
export function termNamed<T extends Pick<TermKnowledge, 'term' | 'synonyms'>>(
  terms: T[],
  word: string,
): T | undefined {
  return (
    terms.find((x) => sameName(x.term, word)) ??
    terms.find((x) => x.synonyms.some((s) => sameName(s, word)))
  );
}

/**
 * What the draft holds of definitions, not applied yet: each concept defined once, as its
 * latest `term.add` says it (a name defined twice is the later one, in its place, as the
 * server keeps one of a casefolded name), the relations and the named things made new.
 */
export function draftedDefinitions(changes: Change[]): {
  terms: TermKnowledge[];
  kinds: RelationType[];
  items: ItemRef[];
} {
  const terms = new Map<string, TermKnowledge>();
  for (const c of changes) {
    if (c.kind !== 'term.add') continue;
    terms.delete(nameKey(c.term.term));
    terms.set(nameKey(c.term.term), c.term);
  }
  return {
    terms: [...terms.values()],
    kinds: changes.flatMap((c) => (c.kind === 'relation_type.add' ? [c.relation] : [])),
    items: changes.flatMap((c): ItemRef[] =>
      c.kind === 'individual.add'
        ? [{ kind: 'individual', id: c.individual.name, label: c.individual.name }]
        : c.kind === 'relation_type.add'
          ? [{ kind: 'relation', id: c.relation.name, label: c.relation.label }]
          : [],
    ),
  };
}

/** Definitions as the engine reads them beside the knowledge (definitionInferences): a kind
 * confirmed into the draft (its `broader`) left out, so it is read again and said taken
 * rather than gone (review R03), wherever it is read. */
export const forInference = (terms: TermKnowledge[]): TermKnowledge[] =>
  terms.map((x) => (x.structure ? { ...x, structure: { ...x.structure, broader: [] } } : x));
