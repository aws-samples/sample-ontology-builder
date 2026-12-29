import { render } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import type { Frame } from '../../components/useAmbient';
import { paintMarker, paintStrands } from '../../components/viz/strands';
import { TrendChart } from './TrendChart';

let draw: (frame: Frame) => void;
vi.mock('../../components/useAmbient', () => ({
  useAmbient: (paint: typeof draw) => {
    draw = paint;
    return null;
  },
}));
vi.mock('../../components/viz/strands', () => ({ paintMarker: vi.fn(), paintStrands: vi.fn() }));

test('a single still frame fits the new canvas before the plot observer has run', () => {
  const xs = ['a', 'b', 'c'];
  render(
    <TrendChart
      xs={xs}
      label="Units"
      reading="number"
      series={[{ name: 'Units', values: [1, 3, 5] }]}
    />,
  );
  const lineTo = vi.fn();
  const ctx = {
    beginPath() {},
    moveTo() {},
    lineTo,
    stroke() {},
  } as unknown as CanvasRenderingContext2D;
  for (const width of [320, 390, 320]) {
    draw({ ctx, width, height: 232, t: 0, still: true });
    const end = width - 24;
    expect(lineTo).toHaveBeenLastCalledWith(end, expect.any(Number));
    expect(vi.mocked(paintStrands).mock.lastCall?.[1].at(-1)?.x).toBe(end);
    expect(vi.mocked(paintMarker).mock.lastCall?.[1].x).toBe(end);
  }
});
