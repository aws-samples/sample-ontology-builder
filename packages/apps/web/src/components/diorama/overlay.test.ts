import { expect, test } from 'vitest';
import { placeLabels } from './overlay';

function layerWithLabels(keys: string[], width = 320) {
  const layer = document.createElement('div');
  Object.defineProperties(layer, {
    clientWidth: { value: width, configurable: true },
    clientHeight: { value: 240 },
  });
  for (const key of keys) {
    const label = document.createElement('span');
    label.dataset.anchor = key;
    Object.defineProperties(label, {
      offsetWidth: { value: 80 },
      offsetHeight: { value: 24 },
    });
    layer.append(label);
  }
  return layer;
}

test('condition and result labels avoid each other, not only source labels', () => {
  const layer = layerWithLabels(['sieve:one', 'sieve:two', 'bar:one']);
  const positions = new Map([
    ['sieve:one', { x: 80, y: 100 }],
    ['sieve:two', { x: 90, y: 108 }],
    ['bar:one', { x: 240, y: 100 }],
  ]);
  placeLabels(layer, (key) => positions.get(key) ?? null, {
    bounded: true,
    avoidOverlap: true,
  });
  const labels = [...layer.children] as HTMLElement[];
  expect(labels[0].style.visibility).not.toBe('hidden');
  expect(labels[1].style.visibility).toBe('hidden');
  expect(labels[2].style.visibility).not.toBe('hidden');
  positions.set('sieve:two', { x: 90, y: 170 });
  placeLabels(layer, (key) => positions.get(key) ?? null, {
    bounded: true,
    avoidOverlap: true,
  });
  expect(labels[1].style.visibility).not.toBe('hidden');
});

test('labels stay inside the resized viewport and offscreen anchors disappear', () => {
  const layer = layerWithLabels(['sieve:one', 'axis:one']);
  const labels = [...layer.children] as HTMLElement[];
  const positions = new Map([
    ['sieve:one', { x: 180, y: 10 }],
    ['axis:one', { x: 310, y: 140 }],
  ]);
  placeLabels(layer, (key) => positions.get(key) ?? null, {
    bounded: true,
    avoidOverlap: true,
  });
  expect(labels[0].style.transform).toBe('translate3d(180px, 32px, 0)');
  Object.defineProperty(layer, 'clientWidth', { value: 200, configurable: true });
  placeLabels(layer, (key) => positions.get(key) ?? null, {
    bounded: true,
    avoidOverlap: true,
  });
  expect(labels[0].style.transform).toBe('translate3d(152px, 32px, 0)');
  expect(labels[1].style.visibility).toBe('hidden');
});
