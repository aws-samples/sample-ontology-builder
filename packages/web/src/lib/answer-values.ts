import type { Reading } from './format';
import { toNumber } from './format';
import type { MetricKnowledge } from './knowledge';
import type { Answer, Measure } from './questions';

const COUNTING = new Set(['count', 'count_distinct']);

/** The measure an answer's column shows: by its label, else by its place after the dimensions. */
function measureAt(answer: Answer, index: number): Measure | undefined {
  const measures = answer.spec?.measures ?? [];
  const named = measures.find((m) => m.label === answer.columns[index]);
  if (named) return named;
  const first = answer.columns.length - measures.length;
  return index >= first ? measures[index - first] : undefined;
}

/**
 * Whether a part of a ratio counts things (rows or distinct subjects) and nothing else:
 * an ad-hoc count, or a metric that is a count and not itself a ratio.
 */
function counts(part: Measure | MetricKnowledge | undefined, metrics: MetricKnowledge[]): boolean {
  if (!part) return false;
  if ('id' in part) return COUNTING.has(part.aggregation) && !part.divide_by;
  if (part.derive || part.divide_by) return false;
  if (part.metric)
    return counts(
      metrics.find((m) => m.id === part.metric),
      metrics,
    );
  return COUNTING.has(part.aggregation ?? '');
}

/** A measure's numerator and denominator, when it is a ratio. */
function ratioParts(
  measure: Measure,
  measures: Measure[],
  metrics: MetricKnowledge[],
): [Measure | MetricKnowledge | undefined, Measure | MetricKnowledge | undefined] | null {
  if (measure.derive) {
    return measure.derive.op === 'ratio'
      ? [measures[measure.derive.of], measures[measure.derive.other ?? -1]]
      : null;
  }
  const metric = measure.metric ? metrics.find((m) => m.id === measure.metric) : undefined;
  const below = measure.divide_by || metric?.divide_by;
  if (!below) return null;
  const denominator = metrics.find((m) => m.id === below);
  // The numerator is the measure itself before it is divided.
  const numerator = metric ? { ...metric, divide_by: null } : { ...measure, divide_by: null };
  return [numerator, denominator];
}

/**
 * How each of an answer's columns reads (null: not a measure), from what its measure
 * computes: a share of a whole and a rate of change as percentages; a count over a count
 * as a percentage too when every value of it lies within 0..1 (a rate of those counted);
 * anything else, an amount over a count among them, as a number. `metrics` (all of them)
 * says what a metric counts; without them a ratio of metrics reads as a number.
 */
export function measureReadings(
  answer: Answer,
  metrics: MetricKnowledge[] = [],
): (Reading | null)[] {
  const measures = answer.spec?.measures ?? [];
  return answer.columns.map((_, index) => {
    const measure = measureAt(answer, index);
    if (!measure) return null;
    const op = measure.derive?.op;
    if (op === 'share' || op === 'change_rate') return 'percent';
    const parts = ratioParts(measure, measures, metrics);
    if (!parts || !parts.every((part) => counts(part, metrics))) return 'number';
    const values = answer.rows.map((row) => toNumber(row[index]));
    return values.every((v) => v === null || (v >= 0 && v <= 1)) ? 'percent' : 'number';
  });
}
