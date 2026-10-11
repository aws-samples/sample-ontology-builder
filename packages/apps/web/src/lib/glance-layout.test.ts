import { expect, test } from 'vitest';
import { layoutGlance } from './glance-layout';

const cloud = () =>
  Array.from({ length: 96 }, (_, i) => ({
    id: `node-${i}`,
    x: Math.cos(i * 2.399) * Math.sqrt(i + 1) * 7,
    y: Math.sin(i * 2.399) * Math.sqrt(i + 1) * 7,
    r: i % 6 === 0 ? 22 : 8,
    concept: i % 6 === 0,
  }));

test.each([154, 210])('a busy graph uses the preview width at height %i', (height) => {
  const nodes = cloud();
  const placed = layoutGlance(nodes, 286, height);
  expect([...placed.keys()]).toEqual(nodes.map((n) => n.id));
  const points = [...placed.values()];
  const xs = points.map((n) => n.x);
  expect(Math.max(...xs) - Math.min(...xs)).toBeGreaterThan(220);
  for (const [i, a] of points.entries()) {
    expect(a.x).toBeGreaterThanOrEqual(10);
    expect(a.x).toBeLessThanOrEqual(276);
    expect(a.y).toBeGreaterThanOrEqual(10);
    expect(a.y).toBeLessThanOrEqual(height - 10);
    for (const b of points.slice(i + 1)) {
      expect(Math.hypot(a.x - b.x, a.y - b.y)).toBeGreaterThan(9);
    }
  }
});

test('fitting is repeatable and leaves the full graph positions untouched', () => {
  const nodes = cloud();
  const before = structuredClone(nodes);
  const first = layoutGlance(nodes, 286, 154);
  expect(layoutGlance(nodes, 286, 154)).toEqual(first);
  layoutGlance(nodes, 420, 210);
  expect(nodes).toEqual(before);
  expect(layoutGlance(nodes, 286, 154)).toEqual(first);
});

test('empty and single-node graphs have a finite, centred layout', () => {
  expect(layoutGlance([], 286, 150).size).toBe(0);
  const node = { id: 'only', x: 72, y: -45, r: 19, concept: true };
  const placed = layoutGlance([node], 286, 150).get(node.id)!;
  expect(placed.x).toBe(143);
  expect(placed.y).toBe(75);
  expect(Number.isFinite(placed.r)).toBe(true);
});
