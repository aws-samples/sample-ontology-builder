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
  if (timeAt < 0 || measureAt < 0 || answer.rows.length < 2) return null;
  const groupAt = columnKinds.flatMap((kind, index) => (kind === 'label' ? [index] : []));
  const times = [...new Set(answer.rows.map((row) => String(row[timeAt])))].sort((a, b) =>
    a.localeCompare(b),
  );
  const groups = new Map<string, Map<string, number | null>>();
  for (const row of answer.rows) {
    const name = groupAt.map((index) => row[index] ?? '—').join(' · ');
    if (!groups.has(name)) groups.set(name, new Map());
    groups.get(name)!.set(String(row[timeAt]), figure(row[measureAt], formats[measureAt]));
  }
  if (groups.size > MOST_SERIES) return null;
  return {
    xs: times.map((time) => timeText(time, formats[timeAt].grain)),
    series: [...groups].map(([name, byTime]) => ({
      name,
      values: times.map((time) => byTime.get(time) ?? null),
    })),
  };
}
