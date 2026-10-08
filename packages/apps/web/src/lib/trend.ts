/**
 * Where a trend's values sit on a chart, as numbers: what the chart draws and what its
 * tests check. A time with no value is no point: each series is drawn as runs between its
 * gaps, never through them, and never as a 0.
 */
export type Box = {
  width: number;
  height: number;
  left: number;
  right: number;
  top: number;
  bottom: number;
};
export type Point = { x: number; y: number; i: number; value: number };

/**
 * Round steps for an axis: 1, 2, 2.5 or 5 times a power of ten, about `count` of them,
 * from a tick at or below the lowest value to one at or above the highest.
 */
export function niceTicks(min: number, max: number, count = 4): number[] {
  if (!Number.isFinite(min) || !Number.isFinite(max)) return [];
  if (min === max) return [min];
  const raw = (max - min) / count;
  const power = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * power).find((s) => s >= raw * 0.999) ?? raw;
  const first = Math.floor(min / step + 1e-9);
  const last = Math.ceil(max / step - 1e-9);
  const ticks: number[] = [];
  for (let k = first; k <= last; k++) ticks.push(Number((k * step).toPrecision(12)) || 0);
  return ticks;
}

/**
 * The scale of a trend: y from 0 (or below, for negatives) to a round top, x evenly by
 * time. Returns where a value is, the ticks, and the runs of each series.
 */
export function trendGeometry(series: (number | null)[][], times: number, box: Box) {
  const values = series.flat().filter((v): v is number => v !== null);
  const lo = Math.min(0, ...values);
  const hi = Math.max(0, ...values);
  const ticks = niceTicks(lo, hi === lo ? lo + 1 : hi);
  const min = Math.min(lo, ticks[0] ?? lo);
  const max = Math.max(hi, ticks.at(-1) ?? hi, min + 1e-9);
  const plotW = box.width - box.left - box.right;
  const plotH = box.height - box.top - box.bottom;
  const x = (i: number) => box.left + (times <= 1 ? plotW / 2 : (i / (times - 1)) * plotW);
  const y = (v: number) => box.top + (1 - (v - min) / (max - min)) * plotH;
  const runs = series.map((values) =>
    runsOf(values).map((run) =>
      run.map((i) => ({ x: x(i), y: y(values[i]!), i, value: values[i]! })),
    ),
  );
  return { x, y, min, max, ticks, runs, baseline: y(Math.max(min, 0)) };
}

/** The indexes of a series' values, cut into runs wherever a value is missing. */
export function runsOf(values: (number | null)[]): number[][] {
  const runs: number[][] = [];
  values.forEach((v, i) => {
    if (v === null) return;
    if (i > 0 && values[i - 1] !== null && runs.length) runs[runs.length - 1].push(i);
    else runs.push([i]);
  });
  return runs;
}

/** The time nearest a point across the plot: the crosshair snaps to it. */
export function nearestTime(px: number, times: number, x: (i: number) => number): number {
  let best = 0;
  for (let i = 1; i < times; i++) if (Math.abs(x(i) - px) < Math.abs(x(best) - px)) best = i;
  return best;
}

/**
 * Which times are labelled along a chart `slot` px a label: the first and the last always,
 * between them one a slot from the one before at least, and none within a slot of the last.
 * The edge labels are drawn inward from their edges (the last one ends at its point), so a
 * label nearer than a slot runs into them: "7월 27일" over "7월 28일".
 */
export function timeTicks(times: number, x: (i: number) => number, slot = 90): number[] {
  if (times <= 0) return [];
  if (times === 1) return [0];
  const last = times - 1;
  const picked = [0];
  for (let i = 1; i < last; i++) {
    if (x(i) - x(picked[picked.length - 1]) >= slot && x(last) - x(i) >= slot) picked.push(i);
  }
  picked.push(last);
  return picked;
}
