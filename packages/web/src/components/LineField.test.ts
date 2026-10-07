import { expect, test } from 'vitest';
import { POINTER_REACH, linkReach, links, nodeCount, scatter, step } from './LineField';

// The entry screens' field of joined points: spread over the whole box, turning back at
// its edges, making way for the pointer, and joined only where two points are near.

const seeded = (seed: number) => () => {
  seed = (seed * 16807) % 2147483647;
  return seed / 2147483647;
};

test('the points cover the whole box, as dense on a small screen as a wide one', () => {
  const nodes = scatter(1440, 900, seeded(7));
  expect(nodes).toHaveLength(nodeCount(1440, 900));
  expect(Math.max(...nodes.map((n) => n.x))).toBeGreaterThan(1440 * 0.8);
  expect(Math.max(...nodes.map((n) => n.y))).toBeGreaterThan(900 * 0.8);
  expect(nodeCount(1440, 900)).toBe(99);
  expect(nodeCount(390, 844)).toBe(25);
  expect(nodeCount(3840, 2160)).toBe(140);
});

test('a point at the edge turns back into the box', () => {
  const node = { x: 1441, y: 450, vx: 0.3, vy: 0, size: 1, pearl: false };
  step([node], 1440, 900, { x: -9999, y: -9999 });
  expect(node.vx).toBe(-0.3);
});

test('the pointer pushes near points away, the nearer the harder, and leaves far ones', () => {
  const near = { x: 110, y: 100, vx: 0, vy: 0, size: 1, pearl: false };
  const nearer = { x: 100, y: 130, vx: 0, vy: 0, size: 1, pearl: false };
  const far = { x: 100 + POINTER_REACH + 10, y: 100, vx: 0, vy: 0, size: 1, pearl: false };
  step([near, nearer, far], 1440, 900, { x: 100, y: 100 });
  expect(near.x).toBeGreaterThan(110);
  expect(nearer.y).toBeGreaterThan(130);
  expect(far.x).toBe(100 + POINTER_REACH + 10);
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
