import { expect, test } from 'vitest';
import { FIELD, linkReach, links, nodeAt, nodeCount } from './LineField';

// The entry screens' field of joined points: the same on every mount at the same moment,
// slow, as dense on any screen, and joined only where two points are near.

test('drawn again at the same moment, the field is the same picture', () => {
  const t = 1_791_400_000.25;
  const once = FIELD.map((n) => nodeAt(n, t, 1440, 900));
  const again = FIELD.map((n) => nodeAt(n, t, 1440, 900));
  expect(again).toEqual(once);
});

test('every point drifts slowly around where it rests, never far from it', () => {
  for (const node of FIELD) {
    const rest = { x: node.x * 1440, y: node.y * 900 };
    let fastest = 0;
    for (let t = 0; t < node.period; t += 0.25) {
      const a = nodeAt(node, t, 1440, 900);
      const b = nodeAt(node, t + 0.25, 1440, 900);
      expect(Math.abs(a.x - rest.x)).toBeLessThanOrEqual(node.ax + 1e-9);
      expect(Math.abs(a.y - rest.y)).toBeLessThanOrEqual(node.ay + 1e-9);
      fastest = Math.max(fastest, Math.hypot(b.x - a.x, b.y - a.y) / 0.25);
    }
    expect(fastest).toBeLessThan(12);
  }
});

test('as dense on a small screen as a wide one, and never more than the field has', () => {
  expect(nodeCount(1440, 900)).toBe(99);
  expect(nodeCount(390, 844)).toBe(25);
  expect(nodeCount(3840, 2160)).toBe(FIELD.length);
});

test('two points are joined only within reach, the nearer the stronger', () => {
  const points = [
    { x: 0, y: 0 },
    { x: 30, y: 0 },
    { x: 120, y: 0 },
    { x: 400, y: 0 },
  ];
  const found = links(points, 100);
  expect(found.map(({ a, b }) => [a, b])).toEqual([
    [0, 1],
    [1, 2],
  ]);
  expect(found[0].strength).toBeCloseTo(1 - 0.09);
  expect(found[1].strength).toBeCloseTo(1 - 0.81);
  expect(linkReach(1440)).toBe(150);
  expect(linkReach(640)).toBe(80);
});
