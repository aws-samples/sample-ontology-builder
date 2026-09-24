import { locale } from '../../i18n';
import type { ConceptInfo } from '../../lib/concept-graph';
import type {
  ColumnKnowledge,
  MetricKnowledge,
  TableKnowledge,
  TermKnowledge,
} from '../../lib/knowledge';
import type { KnowledgeScope } from './knowledge-focus';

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
      has(words, c.concept.label, c.concept.name, c.concept.description, ...c.concept.synonyms),
    ),
    terms: (scope.snapshot.terms ?? []).filter((t) => has(words, t.term, t.meaning, ...t.synonyms)),
    metrics: scope.metrics
      .filter((m) => has(words, m.label, m.name, m.description, ...m.synonyms))
      .map((metric) => ({ metric, table: tables.get(metric.table) })),
    tables: scope.tables.filter((t) => has(words, t.label, t.name, t.description)),
    columns: scope.tables.flatMap((table) =>
      table.columns
        .filter((c) => has(words, c.name, c.label, c.description, ...c.synonyms))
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
