import { act, render } from '@testing-library/react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { useAmbient, type Frame, touchesDialog } from './useAmbient';

// jsdom has no canvas, no layout observers and no media queries: each is the smallest
// stand-in that lets the loop run, and says what it was asked.
let seen: ((entries: { isIntersecting: boolean }[]) => void) | null = null;
let resized: (() => void) | null = null;
let bounds = { width: 320, height: 180 };
beforeEach(() => {
  bounds = { width: 320, height: 180 };
  vi.spyOn(HTMLCanvasElement.prototype, 'getBoundingClientRect').mockImplementation(() => ({
    ...bounds,
    x: 0,
    y: 0,
    top: 0,
    left: 0,
    right: bounds.width,
    bottom: bounds.height,
    toJSON() {},
  }));
  vi.stubGlobal(
    'ResizeObserver',
    class {
      constructor(callback: () => void) {
        resized = callback;
      }
      observe() {}
      disconnect() {}
    },
  );
  vi.stubGlobal(
    'IntersectionObserver',
    class {
      constructor(callback: typeof seen) {
        seen = callback;
      }
      observe() {}
      disconnect() {}
    },
  );
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
    setTransform() {},
    clearRect() {},
  } as unknown as CanvasRenderingContext2D);
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const reduced = (on: boolean) =>
  vi.stubGlobal(
    'matchMedia',
    (query: string) =>
      ({ matches: on && query.includes('reduce'), media: query }) as MediaQueryList,
  );

function Painted({ draw }: { draw: (frame: Frame) => void }) {
  const canvas = useAmbient(draw);
  return <canvas ref={canvas} />;
}

test('for a reader who asks for less motion it draws one complete still frame, and no loop', async () => {
  reduced(true);
  const frame = vi.spyOn(window, 'requestAnimationFrame');
  const draw = vi.fn();
  render(<Painted draw={draw} />);
  await new Promise((done) => setTimeout(done, 80));
  expect(draw).toHaveBeenCalled();
  expect(draw.mock.calls.every(([f]) => f.still === true && f.t === 0)).toBe(true);
  expect(frame).not.toHaveBeenCalled();
});

test('otherwise it moves, and stops drawing once off screen', async () => {
  reduced(false);
  const draw = vi.fn();
  render(<Painted draw={draw} />);
  await new Promise((done) => setTimeout(done, 120));
  const moving = draw.mock.calls.length;
  expect(moving).toBeGreaterThan(1);
  expect(draw.mock.calls.at(-1)![0].still).toBe(false);
  seen!([{ isIntersecting: false }]);
  const stopped = draw.mock.calls.length;
  await new Promise((done) => setTimeout(done, 120));
  expect(draw.mock.calls.length).toBe(stopped);
});

test('resizing behind a modal redraws its frozen phase once and does not resume the loop', async () => {
  reduced(false);
  const draw = vi.fn();
  const { unmount } = render(<Painted draw={draw} />);
  await new Promise((done) => setTimeout(done, 60));
  const dialog = document.createElement('dialog');
  vi.spyOn(dialog, 'matches').mockImplementation((selector) => selector === ':modal');
  await act(async () => {
    dialog.setAttribute('open', '');
    document.body.append(dialog);
  });
  try {
    const phase = draw.mock.calls.at(-1)![0].t;
    draw.mockClear();
    bounds = { width: 640, height: 360 };
    act(() => resized?.());
    expect(draw).toHaveBeenCalledTimes(1);
    expect(draw.mock.calls[0][0]).toMatchObject({ width: 640, height: 360, t: phase });
    await new Promise((done) => setTimeout(done, 60));
    expect(draw).toHaveBeenCalledTimes(1);
    act(() => resized?.());
    expect(draw).toHaveBeenCalledTimes(1);
    await act(async () => dialog.remove());
    await new Promise((done) => setTimeout(done, 60));
    expect(draw.mock.calls.length).toBeGreaterThan(1);
  } finally {
    dialog.remove();
    unmount();
  }
});

test('a zero-size canvas pauses without drawing invalid geometry and recovers when shown', async () => {
  reduced(false);
  const draw = vi.fn();
  render(<Painted draw={draw} />);
  draw.mockClear();
  bounds = { width: 0, height: 0 };
  act(() => resized?.());
  await new Promise((done) => setTimeout(done, 50));
  expect(draw).not.toHaveBeenCalled();
  bounds = { width: 320, height: 180 };
  act(() => resized?.());
  expect(draw).toHaveBeenCalled();
  expect(draw.mock.calls[0][0]).toMatchObject(bounds);
});

const record = (change: Partial<MutationRecord>) =>
  ({ type: 'childList', addedNodes: [], removedNodes: [], ...change }) as unknown as MutationRecord;

test('only a dialog opening, closing, coming or going counts as a dialog change', () => {
  const dialog = document.createElement('dialog');
  const holding = document.createElement('div');
  holding.append(document.createElement('dialog'));
  const row = document.createElement('tr');
  expect(touchesDialog(record({ type: 'attributes' }))).toBe(true);
  expect(touchesDialog(record({ addedNodes: [dialog] as unknown as NodeList }))).toBe(true);
  expect(touchesDialog(record({ removedNodes: [holding] as unknown as NodeList }))).toBe(true);
  expect(touchesDialog(record({ addedNodes: [row] as unknown as NodeList }))).toBe(false);
});
