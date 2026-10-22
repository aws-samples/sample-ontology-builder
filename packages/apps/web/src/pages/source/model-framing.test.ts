import { Vector3 } from 'three';
import type { Diorama } from './knowledge-diorama';
import { modelBounds } from './model-framing';

test('inventory framing includes the whole cell even when its contents occupy only the center', () => {
  const shape = {
    atoms: [{}],
    place: () => ({ x: 0, y: 4, z: 0, w: 4, h: 4, d: 4, alpha: 1 }),
    cells: [{ x: 0, z: 0, size: 200, kind: 'identifier', count: 1 }],
  } as unknown as Diorama;
  const box = modelBounds(shape, 'inventory');
  expect(box.containsPoint(new Vector3(-100, 0, -100))).toBe(true);
  expect(box.containsPoint(new Vector3(100, 0, 112))).toBe(true);
});

test('empty concept plates still frame correctly, and a chosen layer excludes other plates', () => {
  const shape = {
    atoms: [],
    towers: [{ x: 0, z: 0, w: 20 }],
    layers: [
      { key: 'bottom', y: 60 },
      { key: 'empty-top', y: 2400 },
    ],
  } as unknown as Diorama;
  expect(modelBounds(shape, 'concepts').containsPoint(new Vector3(40, 2400, 40))).toBe(true);
  const selected = modelBounds(shape, 'concepts', 'bottom');
  expect(selected.min.y).toBe(60);
  expect(selected.max.y).toBe(60);
});
