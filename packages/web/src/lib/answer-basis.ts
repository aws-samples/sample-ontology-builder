import {
  denominatorName,
  type JoinKnowledge,
  type KnowledgeSnapshot,
  type MetricKnowledge,
  type TableKnowledge,
} from './knowledge';
import type { Answer } from './questions';

/** What one answer was counted from, read off its QuerySpec, its SQL and the knowledge. */
export type AnswerBasis = {
  terms: { term: string; assumed: boolean; meaning?: string }[];
  /** `denominator`: a ratio's, the metric it is divided by (the question's, else the metric's). */
  measures: { label: string; metric?: MetricKnowledge; denominator?: string }[];
  tables: TableKnowledge[];
  joins: JoinKnowledge[];
  /** What it was broken down by. */
  breakdowns: string[];
  /** The question's own conditions. */
  conditions: string[];
  /** Rows the knowledge leaves out of every figure of these tables. */
  leftOut: string[];
  period: string | null;
};

const tableOfMetric = (id: string) => id.split('.').slice(0, -1).join('.');

/** Whether `sql` reads `table`, as `db.table` or `"db"."table"`. */
function reads(sql: string, table: TableKnowledge): boolean {
  const text = sql.toLowerCase().replaceAll('"', '').replaceAll('`', '');
  return text.includes(`${table.database}.${table.name}`.toLowerCase());
}

/**
 * The tables an answer read: those its QuerySpec names (metrics, breakdowns,
 * conditions) and those its SQL reads, so an answer another path wrote shows them too.
 */
export function answerTables(
  answer: Answer,
  snapshot: KnowledgeSnapshot | undefined,
): TableKnowledge[] {
  if (!snapshot) return [];
  const ids = new Set<string>();
  const spec = answer.spec;
  if (spec) {
    spec.measures.forEach((m) => m.metric && ids.add(tableOfMetric(m.metric)));
    spec.dimensions.forEach((d) => ids.add(d.table));
    (spec.filters ?? []).forEach((f) => ids.add(f.table));
  }
  const sql = answer.sql || answer.sql_pretty || '';
  return snapshot.tables.filter((t) => ids.has(t.id) || (sql && reads(sql, t)));
}

export function answerBasis(answer: Answer, snapshot: KnowledgeSnapshot | undefined): AnswerBasis {
  const spec = answer.spec;
  const tables = answerTables(answer, snapshot);
  const ids = new Set(tables.map((t) => t.id));
  const label = (table: string, column: string) => {
    const found = snapshot?.tables
      .find((t) => t.id === table)
      ?.columns.find((c) => c.name === column);
    return found?.label || column;
  };
  return {
    terms: [
      ...(spec?.used_terms ?? []).map((term) => ({
        term,
        assumed: false,
        meaning: snapshot?.terms?.find((w) => w.term === term)?.meaning,
      })),
      ...(spec?.assumed_terms ?? []).map((a) => ({
        term: a.term,
        assumed: true,
        meaning: a.meaning,
      })),
    ],
    measures: (spec?.measures ?? []).map((m) => {
      const metric = m.metric ? snapshot?.metrics.find((x) => x.id === m.metric) : undefined;
      const below = m.divide_by || metric?.divide_by;
      return {
        label: m.label,
        metric,
        denominator: below ? denominatorName(below, snapshot?.metrics) : undefined,
      };
    }),
    tables,
    joins: (snapshot?.joins ?? []).filter((j) => ids.has(j.child_table) && ids.has(j.parent_table)),
    breakdowns: (spec?.dimensions ?? []).map(
      (d) => `${d.label}${d.time_grain ? ` (${d.time_grain})` : ''}`,
    ),
    conditions: (spec?.filters ?? []).map(
      (f) =>
        `${label(f.table, f.column)} ${f.op} ${Array.isArray(f.value) ? f.value.join(', ') : f.value}`,
    ),
    leftOut: tables.flatMap((table) =>
      table.columns
        .filter((c) => c.excludes_rows_when)
        .map((c) => `${c.label || c.name} = ${c.excludes_rows_when}`),
    ),
    period: spec?.period ? `${spec.period.start} ~ ${spec.period.end}` : null,
  };
}
