import { expect, test } from 'vitest';
import { measuresOf, POLL_FAST_MS, POLL_MS, pollEvery } from './questions';

test('a derived figure is made of the measures it names, each once', () => {
  expect(measuresOf({ op: 'share', of: 0 })).toEqual([0]);
  expect(measuresOf({ op: 'ratio', of: 3, other: 0 })).toEqual([3, 0]);
  const twice = { op: '*' as const, left: { measure: 2 }, right: { number: 2 } };
  const formula = { op: '-' as const, left: twice, right: { op: '/' as const, ...sides(0, 2) } };
  expect(measuresOf({ op: 'formula', of: 2, formula })).toEqual([2, 0]);
});

const sides = (left: number, right: number) => ({
  left: { measure: left },
  right: { measure: right },
});

test('a question just asked is read again twice a second, then every two seconds', () => {
  const asked = '2026-10-05T11:40:51.000Z';
  const at = (seconds: number) => new Date(asked).getTime() + seconds * 1000;
  expect(pollEvery(asked, at(0))).toBe(POLL_FAST_MS);
  expect(pollEvery(asked, at(9.9))).toBe(POLL_FAST_MS);
  expect(pollEvery(asked, at(10))).toBe(POLL_MS);
  expect(pollEvery(asked, at(60))).toBe(POLL_MS);
  // A clock behind the server's: still the first seconds, read fast.
  expect(pollEvery(asked, at(-3))).toBe(POLL_FAST_MS);
  expect(pollEvery('not a time', at(0))).toBe(POLL_MS);
});
