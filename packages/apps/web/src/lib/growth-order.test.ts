import { expect, test } from 'vitest';
import { growthOrder } from './growth-order';

// A hub with three tables, a second concept joined to it, and one apart.
const ids = ['hub', 't1', 't2', 't3', 'other', 't4', 'alone'];
const edges: [string, string][] = [
  ['hub', 't1'],
  ['hub', 't2'],
  ['hub', 't3'],
  ['hub', 'other'],
  ['other', 't4'],
];

test('the graph grows from its most connected node, each node from a neighbour already there', () => {
  const { born, from } = growthOrder(ids, edges);
  expect(born.get('hub')).toBe(0);
  edges.forEach(([a, b], i) => {
    const [near, far] = from[i] === 'a' ? [a, b] : [b, a];
    expect(born.get(near)!).toBeLessThan(born.get(far)!);
  });
  // A part on its own grows after, from itself.
  expect(born.get('alone')!).toBeGreaterThan(born.get('t4')!);
});

test('what was learned lately arrives last in its part', () => {
  const { born } = growthOrder(ids, edges, new Set(['t1']));
  const part = ['hub', 't2', 't3', 'other', 't4'];
  expect(part.every((id) => born.get(id)! < born.get('t1')!)).toBe(true);
});

test('however large the graph, it has grown within the time given, the same way each time', () => {
  const many = Array.from({ length: 400 }, (_, i) => `n${i}`);
  const chain = many.slice(1).map((id, i) => [many[i], id] as [string, string]);
  const grown = growthOrder(many, chain, new Set(), { most: 1.6 });
  expect(grown.done).toBeLessThanOrEqual(1.6 + 1e-9);
  expect(growthOrder(many, chain).born).toEqual(grown.born);
  expect(growthOrder([], []).done).toBe(0);
});
