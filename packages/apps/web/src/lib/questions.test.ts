import { expect, test } from 'vitest';
import { POLL_FAST_MS, POLL_MS, pollEvery } from './questions';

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
