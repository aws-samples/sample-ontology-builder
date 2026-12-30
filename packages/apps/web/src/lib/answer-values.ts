import type { Reading } from './format';
import type { KnowledgeSnapshot, MetricKnowledge } from './knowledge';
import { isCondition, type Answer, type Measure } from './questions';

/** Roles belong to this exact returned layout; missing and legacy schemas have no role. */
export function returnedRole(answer: Answer, index: number) {
  const schema = answer.column_schema;
  return schema?.version === 1 && schema.columns.length === answer.columns.length
    ? schema.columns[index]?.role
    : undefined;
}

/** The column a returned one was added beside, to give its name or say what kind it is. */
export function besideColumn(answer: Answer, index: number): number | null {
  return returnedRole(answer, index) ? (answer.column_schema!.columns[index].of ?? null) : null;
}

/** The measure an answer's column shows: by its label, else by its place after the dimensions. */
function measureAt(answer: Answer, index: number): Measure | undefined {
  const measures = answer.spec?.measures ?? [];
  const role = returnedRole(answer, index);
  if (role && role !== 'unknown' && role !== 'measure') return undefined;
  const named = measures.find((m) => m.label === answer.columns[index]);
  if (named) return named;
  const first = answer.columns.length - measures.length;
  return index >= first ? measures[index - first] : undefined;
}

/** Distinct subjects counted: which ones (a concept, else the column), where, under what. */
type Counted = { subject: string; table: string; conditions: Set<string> };

const condition = (table: string, f: { column: string; op: string; value: unknown }) =>
  `${table}.${f.column} ${f.op} ${JSON.stringify(f.value)}`;

/** A column's subject: the concept whose key it is, else the column itself. */
function subjectOf(table: string, column: string, snapshot: KnowledgeSnapshot): string {
  const concept = snapshot.concepts?.find((c) =>
    c.bindings.some((b) => b.table === table && b.columns.length === 1 && b.columns[0] === column),
  );
  return concept ? `concept:${concept.name}` : `${table}.${column}`;
}

/**
 * What a metric counts, when it counts distinct subjects and is no ratio itself; `dividing`,
 * a ratio's numerator: what it counts before it is divided.
 */
function countedMetric(
  metric: MetricKnowledge | undefined,
  snapshot: KnowledgeSnapshot,
  dividing = false,
): Counted | null {
  if (!metric || metric.aggregation !== 'count_distinct' || !metric.target_column) return null;
  if (metric.divide_by && !dividing) return null;
  return {
    subject: subjectOf(metric.table, metric.target_column, snapshot),
    table: metric.table,
    conditions: new Set(metric.filters.map((f) => condition(metric.table, f))),
  };
}

/** What a measure counts, when it counts distinct subjects: its metric's, narrowed by its own. */
function countedMeasure(
  measure: Measure | undefined,
  snapshot: KnowledgeSnapshot,
  dividing = false,
): Counted | null {
  if (!measure || measure.derive || (measure.divide_by && !dividing)) return null;
  const base = measure.metric
    ? countedMetric(
        snapshot.metrics.find((m) => m.id === measure.metric),
        snapshot,
        dividing,
      )
    : measure.aggregation === 'count_distinct' && measure.table && measure.column
      ? {
          subject: subjectOf(measure.table, measure.column, snapshot),
          table: measure.table,
          conditions: new Set<string>(),
        }
      : null;
  if (!base) return null;
  (measure.filters ?? []).forEach((f) =>
    base.conditions.add(isCondition(f) ? condition(f.table, f) : `tree ${JSON.stringify(f)}`),
  );
  (measure.rows_in ?? []).forEach((r) => base.conditions.add(`rows_in ${JSON.stringify(r)}`));
  return base;
}

/**
 * Whether the numerator's subjects are some of the denominator's: the same subjects, under
 * every condition the denominator has and more; or, from another table, the subjects the
 * denominator counts all of (its table's rows are the concept's instances, none left out).
 */
function within(numerator: Counted, denominator: Counted, snapshot: KnowledgeSnapshot): boolean {
  if (numerator.subject !== denominator.subject) return false;
  if (numerator.table === denominator.table) {
    return (
      [...denominator.conditions].every((c) => numerator.conditions.has(c)) &&
      numerator.conditions.size > denominator.conditions.size
    );
  }
  const whole = snapshot.concepts?.some(
    (c) =>
      `concept:${c.name}` === denominator.subject &&
      c.bindings.some((b) => b.table === denominator.table && b.identity),
  );
  return Boolean(whole) && denominator.conditions.size === 0;
}

/** A ratio's numerator and denominator, as what each counts (null: not distinct subjects). */
function ratioParts(
  measure: Measure,
  measures: Measure[],
  snapshot: KnowledgeSnapshot,
): [Counted | null, Counted | null] | null {
  if (measure.derive) {
    return measure.derive.op === 'ratio'
      ? [
          countedMeasure(measures[measure.derive.of], snapshot),
          countedMeasure(measures[measure.derive.other ?? -1], snapshot),
        ]
      : null;
  }
  const metric = measure.metric ? snapshot.metrics.find((m) => m.id === measure.metric) : undefined;
  const below = measure.divide_by || metric?.divide_by;
  if (!below) return null;
  // The numerator is the measure itself before it is divided.
  return [
    countedMeasure(measure, snapshot, true),
    countedMetric(
      snapshot.metrics.find((m) => m.id === below),
      snapshot,
    ),
  ];
}

/**
 * How each of an answer's columns reads (null: not a measure), by what its measure means,
 * never by its values (a measure reads the same in every period): a share of a whole and
 * a rate of change, and a place read as a fraction of the rows (a percent rank, a
 * cumulative share) as percentages; a ratio as a percentage only when it counts distinct
 * subjects among the same subjects, the numerator some of the denominator's; any other
 * ratio (events per subject, one subject per another, an amount per subject) as a number.
 * Without the knowledge a ratio of metrics reads as a number.
 */
export function measureReadings(answer: Answer, snapshot?: KnowledgeSnapshot): (Reading | null)[] {
  const measures = answer.spec?.measures ?? [];
  const told = answer.column_readings ?? [];
  return answer.columns.map((_, index) => {
    // The server's reading, whichever path answered (a share in SQL another path wrote).
    if (told.length === answer.columns.length && told[index] === 'percentage_points')
      return 'percentage_points';
    if (told[index] === 'percent' || told[index] === 'usd') return told[index];
    const measure = measureAt(answer, index);
    if (!measure) return null;
    const op = measure.derive?.op;
    if (op === 'share' || op === 'change_rate' || op === 'percent_rank' || op === 'cume_dist')
      return 'percent';
    if (!snapshot && !measure.derive) return 'number';
    const known = snapshot ?? ({ metrics: [], concepts: [] } as unknown as KnowledgeSnapshot);
    const parts = ratioParts(measure, measures, known);
    const [numerator, denominator] = parts ?? [null, null];
    return numerator && denominator && within(numerator, denominator, known) ? 'percent' : 'number';
  });
}
