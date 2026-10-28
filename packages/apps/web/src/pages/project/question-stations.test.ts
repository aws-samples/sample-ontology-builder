import { expect, test } from 'vitest';
import { extendProgress, pathKnown, reached } from './question-stations';

test('the path is known once a spec is read, or a later path runs; a greeting never shows one', () => {
  expect(pathKnown('', '')).toBe(false);
  expect(pathKnown('queryspec', '')).toBe(false);
  expect(pathKnown('queryspec', 'interpret')).toBe(false);
  expect(pathKnown('queryspec', 'retry')).toBe(true);
  expect(pathKnown('queryspec', 'query')).toBe(true);
  expect(pathKnown('ontop', '')).toBe(true);
  expect(pathKnown('direct', '')).toBe(true);
});

test('only the stations reached: the QuerySpec steps, or the paths passed by and the one trying', () => {
  const at = (...args: Parameters<typeof reached>) =>
    reached(...args).map((s) => `${s.key}:${s.state}`);
  expect(at('queryspec', 'query')).toEqual(['interpret:done', 'query:now']);
  expect(at('queryspec', 'review')).toEqual(['interpret:done', 'query:done', 'review:now']);
  expect(at('queryspec', 'retry')).toEqual(['interpret:done', 'retry:now']);
  expect(at('ontop', '', ['queryspec'])).toEqual(['path.queryspec:passed', 'path.ontop:now']);
  expect(at('direct', '', ['queryspec', 'ontop'])).toEqual([
    'path.queryspec:passed',
    'path.ontop:passed',
    'path.direct:now',
  ]);
  expect(at('direct', 'review', ['queryspec'])).toEqual([
    'path.queryspec:passed',
    'path.direct:done',
    'review:now',
  ]);
});

test('observed retry attempts remain in order when the engine changes', () => {
  let entries = extendProgress([], 'queryspec', 'interpret');
  entries = extendProgress(entries, 'queryspec', 'retry');
  entries = extendProgress(entries, 'queryspec', 'query');
  entries = extendProgress(entries, 'queryspec', 'retry');
  entries = extendProgress(entries, 'ontop', '', ['queryspec']);
  expect(entries.map((entry) => entry.key)).toEqual([
    'interpret',
    'retry',
    'query',
    'retry',
    'path.ontop',
  ]);
  expect(entries.filter((entry) => entry.state === 'now')).toHaveLength(1);
  expect(extendProgress(entries, 'ontop', '', ['queryspec'])).toBe(entries);
  entries = extendProgress(entries, 'ontop', 'review', ['queryspec']);
  expect(entries.at(-2)?.state).toBe('done');
  expect(entries.at(-1)?.key).toBe('review');
});
