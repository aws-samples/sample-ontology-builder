import i18n from '../i18n';
import { conditionWords } from './condition-words';
import { internalColumn } from './identifier-reference';
import type { components } from './api/schema.gen';
import { denominatorName, type KnowledgeSnapshot, type MetricKnowledge } from './knowledge';
import { laneOf, type Lane } from './knowledge-map';
import type { Answer } from './questions';

/** A deterministic restriction of the rows the query starts from. */
export type RelatedRecordsPopulation = components['schemas']['ReadPopulation'];

/** What the engine read for an answer, recorded with it (answer.read). */
export type AnswerRead = components['schemas']['Read'];

/**
 * What one answer was counted from. How the question was read (words, measures, what it
 * was broken down by) is its QuerySpec's; what was read (tables, joins, conditions, rules,
 * periods) is only what the engine recorded with it, never worked out again from its SQL
 * or from the knowledge as it is now. An answer from before that was recorded has none.
 */
export type AnswerBasis = {
  terms: { term: string; assumed: boolean; meaning?: string }[];
  /** `denominator`: a ratio's, the metric it is divided by (the question's, else the metric's). */
  measures: { label: string; metric?: MetricKnowledge; denominator?: string }[];
  /** What it was broken down by. */
  breakdowns: string[];
  /** What the engine read, or null when the answer has no record of it. */
  read: {
    /** Named as when it was answered; `lane` from the knowledge now, for its hue only. */
    tables: { id: string; label: string; lane?: Lane }[];
    joins: { from: string; to: string; on: string }[];
    /** Whether every join was recorded. */
    joinsComplete: boolean;
    /** The question's own conditions. */
    conditions: string[];
    /** Rules that left rows out; null when the path does not record them (SQL a model wrote). */
    rules: string[] | null;
    periods: string[];
    /**
     * Each answer column that is a division, read off the SQL it ran: what its numerator
     * and its denominator count ("X인 Y의 비율" over every Y, or over a part of them).
     */
    /** `label`: the answer's column it is, as the reader sees it (none: not resolved). */
    ratios: { label?: string; numerator: string; denominator: string }[];
    version: number;
  } | null;
};

type ReadCounted = components['schemas']['ReadCounted'];

/** One side of a ratio in words: what it counts, of which column, over which tables. */
function countedText(side: ReadCounted): string {
  const t = i18n.t.bind(i18n);
  if (!side.aggregation) return side.sql || side.column_label || side.column;
  const what = t(`project:basis.aggregation.${side.aggregation}` as never, {
    defaultValue: side.aggregation,
  });
  const of = side.column_label || '';
  // Over the table its rows are driven from (a population joined onto events is not it).
  const over = side.rows_from
    ? side.rows_from.label || side.rows_from.id
    : side.tables.map((x) => x.label || x.id).join(', ');
  const kept = side.condition ? ` · ${t('project:basis.only', { condition: side.condition })}` : '';
  return `${[what, of].filter(Boolean).join(' ')}${over ? ` · ${over}` : ''}${kept}`;
}

const tableOf = (column: string) =>
  internalColumn(column)?.table ?? column.split('.').slice(0, 2).join('.');

/** The tables an answer read, as it recorded them (none when it has no record). */
export function answerTables(answer: Answer): string[] {
  return answer.read?.tables.map((t) => t.id) ?? [];
}

export function answerBasis(answer: Answer, snapshot: KnowledgeSnapshot | undefined): AnswerBasis {
  const spec = answer.spec;
  const read = answer.read;
  const t = i18n.t.bind(i18n);
  const label = new Map(read?.tables.map((x) => [x.id, x.label]) ?? []);
  const named = (column: string) => {
    const table = tableOf(column);
    return `${label.get(table) ?? table}.${internalColumn(column)?.column ?? column.split('.').slice(2).join('.')}`;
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
    breakdowns: (spec?.dimensions ?? []).map(
      (d) => `${d.label}${d.time_grain ? ` (${d.time_grain})` : ''}`,
    ),
    read: read
      ? {
          tables: read.tables.map((x) => {
            const known = snapshot?.tables.find((k) => k.id === x.id);
            return { id: x.id, label: x.label || x.id, lane: known ? laneOf(known) : undefined };
          }),
          joins: read.joins.map((j) => ({
            from: label.get(tableOf(j.child)) ?? tableOf(j.child),
            to: label.get(tableOf(j.parent)) ?? tableOf(j.parent),
            on: `${named(j.child)} = ${named(j.parent)}`,
          })),
          joinsComplete: read.joins_complete,
          conditions: (read.filters ?? []).map((f) =>
            conditionWords(f.column_label || f.column, f.op, f.values),
          ),
          rules:
            read.rules == null
              ? null
              : read.rules.map((r) =>
                  r.how === 'hidden'
                    ? t('project:basis.hiddenRule')
                    : `${r.table_label} · ${r.column_label || r.column} = ${r.value}`,
                ),
          periods: read.periods.map((p) => {
            const table = label.get(p.table) ?? p.table;
            const span =
              p.start || p.end
                ? `${p.start ?? '…'} ~ ${p.end ?? '…'}`
                : t(`project:basis.periodHow.${p.how || 'none'}` as never, {
                    defaultValue: p.how,
                  });
            return `${table} · ${span}`;
          }),
          ratios: (read.ratios ?? []).map((r) => ({
            // The SQL's alias (m0) is never shown: the answer's column at its place is.
            label: r.position != null ? answer.columns?.[r.position] : undefined,
            numerator: countedText(r.numerator),
            denominator: countedText(r.denominator),
          })),
          version: read.knowledge_version,
        }
      : null,
  };
}
