import { figure, timeText, type ColumnFormat, type ColumnKind } from './answer-columns';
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
