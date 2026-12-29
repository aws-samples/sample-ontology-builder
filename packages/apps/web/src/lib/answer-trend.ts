import {
  answerColumns,
  engineNumber,
  figure,
  timeText,
  type ColumnFormat,
  type ColumnKind,
} from './answer-columns';
import { returnedRole } from './answer-values';
import type { Answer } from './questions';

/** The most lines one chart draws: past it lines are not told apart, and the table says it. */
export const MOST_SERIES = 4;

/** One line: a group's values along the chart's times (null where the group has no row). */
export type Series = { name: string; values: (number | null)[] };

/**
 * An answer along time as lines: one per group of its other dimensions (their values
 * together name it), each along the times the answer has. None when there is no time or
 * one row, or more groups than lines can be told apart: the table shows those.
 */
export function answerTrend(
  answer: Answer,
  formats: ColumnFormat[],
  measureAt: number,
): { xs: string[]; series: Series[] } | null {
  const columnKinds: ColumnKind[] = formats.map((f) => f.kind);
  const timeAt = columnKinds.indexOf('time');
  if (
    timeAt < 0 ||
    timeAt !== columnKinds.lastIndexOf('time') ||
    measureAt < 0 ||
    answer.rows.length < 2
  )
    return null;
  const groupAt = columnKinds.flatMap((kind, index) => (kind === 'label' ? [index] : []));
  const times = new Set<string>();
  const groups = new Map<string, { key: (string | null)[]; byTime: Map<string, number | null> }>();
  for (const row of answer.rows) {
    const time = row[timeAt];
    if (!time) return null;
    times.add(time);
    const key = groupAt.map((index) => row[index]);
    const name = key.map((value) => value ?? '-').join(' · ');
    const group = groups.get(name);
    // A legend must name one group, and a point must represent one row.
    // Keep the table when drawing would merge groups or overwrite a value.
    if (group && (group.byTime.has(time) || key.some((value, i) => value !== group.key[i])))
      return null;
    const byTime = group?.byTime ?? new Map<string, number | null>();
    if (!group) {
      if (groups.size === MOST_SERIES) return null;
      groups.set(name, { key, byTime });
    }
    byTime.set(time, figure(row[measureAt], formats[measureAt]));
  }
  const ordered = [...times].sort((a, b) => a.localeCompare(b));
  const xs = ordered.map((time) => timeText(time, formats[timeAt].grain));
  if (new Set(xs).size !== xs.length) return null;
  return {
    xs,
    series: [...groups].map(([name, { byTime }]) => ({
      name,
      values: ordered.map((time) => byTime.get(time) ?? null),
    })),
  };
}

// A chart uses binary numbers to position its points. Do not let distinct
// amounts collapse to the same point when identifying a peak.
function safePlotValue(value: string) {
  return /^-?(?:0|[1-9]\d*)(?:\.\d+)?$/.test(value) && value.replace(/[^0-9]/g, '').length <= 15;
}

// The plot spaces points evenly. Two series missing the same period
// still cannot be read as a continuous calendar.
function regularCalendar(answer: Answer, grain: string) {
  let previous: number | undefined;
  for (const [time] of answer.rows) {
    if (!time) return false;
    const day = grain === 'month' && /^\d{4}-\d{2}$/.test(time) ? time + '-01' : time;
    if (!/^\d{4}-\d{2}-\d{2}$/.test(day)) return false;
    const date = new Date(day);
    if (!Number.isFinite(date.getTime()) || date.toISOString().slice(0, 10) !== day) return false;
    let step = date.getTime() / 86400000;
    if (grain === 'month' || grain === 'year') {
      if (date.getUTCDate() !== 1 || (grain === 'year' && date.getUTCMonth() !== 0)) return false;
      step =
        grain === 'month' ? date.getUTCFullYear() * 12 + date.getUTCMonth() : date.getUTCFullYear();
    } else if (grain !== 'day' && grain !== 'week') return false;
    if (previous !== undefined && step - previous !== (grain === 'week' ? 7 : 1)) return false;
    previous = step;
  }
  return true;
}

/** Two complete series along the very same dimension can share a cursor.
 * Keep separate scales and tables. Neither the labels nor the number of
 * rows alone identifies a time axis. */
export function pairedTrends(answers: (Answer | null | undefined)[]) {
  if (answers.length !== 2) return false;
  const [a, b] = answers;
  if (!a || !b || a.rows.length < 5 || a.rows.length !== b.rows.length) return false;
  const dimension = a.spec?.dimensions[0];
  if (!dimension?.time_grain || !dimension.table || !dimension.column) return false;
  const labels = [a, b].map((answer) => answer.columns[1]?.trim().normalize().toLowerCase());
  if (
    !labels[0] ||
    !labels[1] ||
    labels[0] === labels[1] ||
    !regularCalendar(a, dimension.time_grain)
  )
    return false;
  return answers.every((answer) => {
    if (!answer?.spec || answer.engine !== 'queryspec' || answer.columns.length !== 2) return false;
    const { dimensions, measures } = answer.spec;
    if (
      answer.column_types?.length !== 2 ||
      !engineNumber(answer.column_types[1]) ||
      returnedRole(answer, 0) !== 'dimension' ||
      returnedRole(answer, 1) !== 'measure' ||
      dimensions.length !== 1 ||
      measures.length !== 1 ||
      measures[0].label !== answer.columns[1] ||
      dimensions[0].label !== answer.columns[0] ||
      dimensions[0].time_grain !== dimension.time_grain ||
      dimensions[0].table !== dimension.table ||
      dimensions[0].column !== dimension.column ||
      !answer.rows.every(
        ([time, value, ...extra], i) =>
          !extra.length && time && time === a.rows[i][0] && value != null && safePlotValue(value),
      )
    )
      return false;
    const formats = answerColumns(answer);
    if (formats[0].kind !== 'time' || formats[1].kind !== 'measure' || !formats[1].numeric)
      return false;
    const data = answerTrend(answer, formats, 1);
    return (
      data?.series.length === 1 &&
      data.series[0].values.every((v) => v !== null && Number.isFinite(v))
    );
  });
}
