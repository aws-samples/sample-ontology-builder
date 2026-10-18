import { locale } from '../../i18n';
import type { ConceptInfo } from '../../lib/concept-graph';
import type {
  ColumnKnowledge,
  MetricKnowledge,
  TableKnowledge,
  TermKnowledge,
} from '../../lib/knowledge';
import { formWords, proposalsOf } from '../../lib/knowledge';
import type { KnowledgeScope, ListKind } from './knowledge-focus';
import { conceptsToReview } from './KnowledgeLists';

/** A code a dictionary names, found by its code or its name. */
export type FoundCode = { table: TableKnowledge; column: string; code: string; label: string };

/** Everything the knowledge holds that a search finds, by kind. */
export type Found = {
  concepts: ConceptInfo[];
  terms: TermKnowledge[];
  metrics: { metric: MetricKnowledge; table: TableKnowledge | undefined }[];
  tables: TableKnowledge[];
  columns: { table: TableKnowledge; column: ColumnKnowledge }[];
  codes: FoundCode[];
};

export const FOUND_KINDS = ['concepts', 'terms', 'metrics', 'tables', 'columns', 'codes'] as const;

const has = (words: string, ...texts: (string | null | undefined)[]) =>
  texts.some((text) => text?.toLocaleLowerCase(locale()).includes(words));

/**
 * One search over the whole knowledge: concepts and their other names, learned terms,
 * metrics, tables, columns and the codes dictionaries name. `words` as typed.
 */
export function searchKnowledge(scope: KnowledgeScope, typed: string): Found | null {
  const words = typed.trim().toLocaleLowerCase(locale());
  if (!words) return null;
  const tables = new Map(scope.tables.map((t) => [t.id, t]));
  const codes: FoundCode[] = [];
  for (const domain of scope.snapshot.code_domains ?? []) {
    const table = tables.get(domain.table);
    if (!table) continue;
    for (const [code, label] of Object.entries(domain.values)) {
      if (has(words, code, label)) codes.push({ table, column: domain.code_column, code, label });
    }
  }
  return {
    concepts: scope.concepts.concepts.filter((c) =>
      has(
        words,
        c.concept.label,
        c.concept.name,
        c.concept.description,
        ...c.concept.synonyms,
        ...formWords(c.concept),
      ),
    ),
    terms: (scope.snapshot.terms ?? []).filter((t) =>
      has(words, t.term, t.meaning, ...t.synonyms, ...formWords(t)),
    ),
    metrics: scope.metrics
      .filter((m) => has(words, m.label, m.name, m.description, ...m.synonyms, ...formWords(m)))
      .map((metric) => ({ metric, table: tables.get(metric.table) })),
    tables: scope.tables.filter((t) => has(words, t.label, t.name, t.description, ...formWords(t))),
    columns: scope.tables.flatMap((table) =>
      table.columns
        .filter((c) => has(words, c.name, c.label, c.description, ...c.synonyms, ...formWords(c)))
        .map((column) => ({ table, column })),
    ),
    codes,
  };
}

export const foundCount = (found: Found) =>
  FOUND_KINDS.reduce((sum, kind) => sum + found[kind].length, 0);

/** The graph nodes to light: what was found, and the tables holding found metrics, columns and codes. */
export function foundNodes(found: Found): Set<string> {
  return new Set([
    ...found.concepts.map((c) => `c:${c.concept.name}`),
    ...found.terms.map((t) => `w:${t.term}`),
    ...found.tables.map((t) => `t:${t.id}`),
    ...found.metrics.flatMap((m) => (m.table ? [`t:${m.table.id}`] : [])),
    ...found.columns.map((c) => `t:${c.table.id}`),
    ...found.codes.map((c) => `t:${c.table.id}`),
  ]);
}

/** The tables a found thing lives in, for the table map. */
export function foundTables(found: Found): Set<string> {
  return new Set(
    [...foundNodes(found)].filter((id) => id.startsWith('t:')).map((id) => id.slice(2)),
  );
}

/** What a list shows, lit on the map: the graph's nodes, the table map's tables, how many. */
export type Lit = { nodes: Set<string>; tables: Set<string>; count: number };

/** What one answer was counted from, to light on the map: its tables and its terms. */
export type AnswerTrace = { title: string; tables: string[]; terms: string[] };

/** The answer's tables, the concepts holding them, and its terms, lit together. */
export function traceNodes(trace: AnswerTrace, scope: KnowledgeScope): Lit {
  const tables = new Set(trace.tables);
  const terms = new Set(trace.terms);
  const nodes = [
    ...[...tables].map((id) => `t:${id}`),
    ...scope.concepts.concepts
      .filter((c) => c.tables.some((t) => tables.has(t)) || c.terms.some((w) => terms.has(w.term)))
      .map((c) => `c:${c.concept.name}`),
    ...[...terms].map((term) => `w:${term}`),
  ];
  return { nodes: new Set(nodes), tables, count: tables.size + terms.size };
}

export function listNodes(list: ListKind, scope: KnowledgeScope): Lit | null {
  const concepts = (names: string[]) => names.map((n) => `c:${n}`);
  // A table lights with the concepts that hold it: a lone square is too small to be seen.
  const tables = (ids: Iterable<string>) => {
    const lit = new Set(ids);
    const holding = scope.concepts.concepts
      .filter((c) => c.tables.some((t) => lit.has(t)))
      .map((c) => `c:${c.concept.name}`);
    return [...[...lit].map((id) => `t:${id}`), ...holding];
  };
  let nodes: string[];
  let count: number;
  switch (list) {
    case 'project':
      return null;
    case 'concepts':
      nodes = concepts(scope.concepts.concepts.map((c) => c.concept.name));
      count = nodes.length;
      break;
    case 'tables':
    case 'joins':
    case 'codes':
      nodes = tables(
        list === 'tables'
          ? scope.tables.map((t) => t.id)
          : list === 'joins'
            ? scope.joins.flatMap((j) => [j.child_table, j.parent_table])
            : (scope.snapshot.code_domains ?? []).map((d) => d.table),
      );
      count = nodes.length;
      break;
    case 'metrics': {
      const valid = scope.metrics.filter((m) => m.status === 'valid');
      nodes = tables(valid.map((m) => m.table));
      count = nodes.length;
      break;
    }
    case 'terms': {
      const terms = scope.snapshot.terms ?? [];
      nodes = [
        ...terms.map((t) => `w:${t.term}`),
        ...scope.concepts.concepts.filter((c) => c.terms.length).map((c) => `c:${c.concept.name}`),
      ];
      count = terms.length;
      break;
    }
    case 'reviews':
      nodes = concepts(conceptsToReview(scope).map((r) => r.info.concept.name));
      count = nodes.length;
      break;
    case 'proposals': {
      const touched = [
        ...proposalsOf(scope.tables, scope.metrics, scope.snapshot.definition_pairs).flatMap((p) =>
          p.table ? [p.table.id] : [],
        ),
        ...scope.pending.flatMap((set) =>
          set.changes.flatMap((change) => {
            const c = change as {
              table?: string;
              metric?: string;
              term?: { refers?: { table?: string | null }[] };
            };
            if (c.table) return [c.table];
            if (c.metric) return scope.metrics.filter((m) => m.id === c.metric).map((m) => m.table);
            // A word taught waits on the tables it points at.
            return (typeof c.term === 'object' ? (c.term.refers ?? []) : []).flatMap((r) =>
              r.table ? [r.table] : [],
            );
          }),
        ),
      ];
      nodes = tables(touched);
      count = nodes.length;
      break;
    }
  }
  // What a table list counts is its tables, not the concepts lit with them.
  const litTables = nodes.filter((id) => id.startsWith('t:')).length;
  if (['tables', 'joins', 'codes', 'metrics', 'proposals'].includes(list)) count = litTables;
  return {
    nodes: new Set(nodes),
    tables: new Set(nodes.filter((id) => id.startsWith('t:')).map((id) => id.slice(2))),
    count,
  };
}
