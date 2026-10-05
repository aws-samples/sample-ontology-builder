import { expect, test } from 'vitest';
import { nearestTime, niceTicks, runsOf, trendGeometry, timeTicks } from './trend';

const box = { width: 600, height: 200, left: 50, right: 50, top: 0, bottom: 0 };

test('axis steps are round, 1, 2, 2.5 or 5 times a power of ten, from below to above the values', () => {
  expect(niceTicks(0, 263)).toEqual([0, 100, 200, 300]);
  expect(niceTicks(0, 0.0457)).toEqual([0, 0.02, 0.04, 0.06]);
  expect(niceTicks(-30, 70)).toEqual([-50, -25, 0, 25, 50, 75]);
  expect(niceTicks(0, 80)).toEqual([0, 20, 40, 60, 80]);
  expect(niceTicks(5, 5)).toEqual([5]);
  expect(niceTicks(Number.NaN, 1)).toEqual([]);
});

test('a series is cut into runs at every missing value, however many and wherever', () => {
  expect(runsOf([1, 2, null, 3, 4])).toEqual([
    [0, 1],
    [3, 4],
  ]);
  expect(runsOf([null, 1, null, null, 2, 3, null])).toEqual([[1], [4, 5]]);
  expect(runsOf([null, null])).toEqual([]);
  expect(runsOf([])).toEqual([]);
  expect(runsOf([0, 0])).toEqual([[0, 1]]);
});

test('the scale starts at 0, reaches past every value, and puts 0 on the baseline', () => {
  const g = trendGeometry([[10, 40, null, 263]], 4, box);
  expect(g.min).toBe(0);
  expect(g.max).toBeGreaterThanOrEqual(263);
  expect(g.baseline).toBe(g.y(0));
  expect(g.y(263)).toBeGreaterThanOrEqual(box.top);
  // Negative values go below 0, and 0 stays where it is read.
  const down = trendGeometry([[-40, 20]], 2, box);
  expect(down.min).toBeLessThanOrEqual(-40);
  expect(down.y(0)).toBeLessThan(down.y(-40));
});

test('times are evenly spaced across the plot, one alone in the middle', () => {
  const g = trendGeometry([[1, 2, 3]], 3, box);
  expect([g.x(0), g.x(1), g.x(2)]).toEqual([50, 300, 550]);
  expect(trendGeometry([[1]], 1, box).x(0)).toBe(300);
});

test('the crosshair snaps to the nearest time', () => {
  const g = trendGeometry([[1, 2, 3, 4, 5]], 5, box);
  expect(nearestTime(0, 5, g.x)).toBe(0);
  expect(nearestTime(170, 5, g.x)).toBe(1);
  expect(nearestTime(430, 5, g.x)).toBe(3);
  expect(nearestTime(9999, 5, g.x)).toBe(4);
});

test('the time labels are a slot apart, the last one too: no label runs into the end', () => {
  // 29 days over 600px: the old thinning put the 28th within half a slot of the 29th.
  const x = (i: number) => (i * 600) / 28;
  const ticks = timeTicks(29, x);
  expect(ticks[0]).toBe(0);
  expect(ticks[ticks.length - 1]).toBe(28);
  for (let k = 1; k < ticks.length; k++) {
    expect(x(ticks[k]) - x(ticks[k - 1])).toBeGreaterThanOrEqual(90);
  }
  expect(timeTicks(1, x)).toEqual([0]);
  expect(timeTicks(2, (i) => i * 40)).toEqual([0, 1]);
  expect(timeTicks(0, x)).toEqual([]);
});
