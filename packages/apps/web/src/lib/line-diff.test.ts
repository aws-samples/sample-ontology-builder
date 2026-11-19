import { expect, test } from 'vitest';
import { diffHunks, lineDiff } from './line-diff';

test('a changed line is removed then added, the rest kept', () => {
  expect(lineDiff('a\nb\nc', 'a\nB\nc\nd')).toEqual([
    { op: 'same', text: 'a' },
    { op: 'del', text: 'b' },
    { op: 'add', text: 'B' },
    { op: 'same', text: 'c' },
    { op: 'add', text: 'd' },
  ]);
  expect(lineDiff('x', 'x')).toEqual([{ op: 'same', text: 'x' }]);
});

test('long unchanged runs are skipped around the changes', () => {
  const before = Array.from({ length: 20 }, (_, i) => `line ${i}`);
  const after = before.map((line, i) => (i === 10 ? 'changed' : line));
  const hunks = diffHunks(lineDiff(before.join('\n'), after.join('\n')), 2);
  expect(hunks[0]).toEqual({ op: 'skip', count: 8 });
  expect(hunks.filter((h) => h.op !== 'skip')).toHaveLength(6);
  expect(hunks.at(-1)).toEqual({ op: 'skip', count: 7 });
});
