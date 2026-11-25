import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useTheme } from '../lib/theme';
import { prefersReducedMotion } from './motion';

/** What a frame is drawn with: the context in CSS pixels, its size, and the time. */
export type Frame = {
  ctx: CanvasRenderingContext2D;
  width: number;
  height: number;
  t: number;
  /** The one frame drawn for a reader who asks for less motion: draw it complete. */
  still: boolean;
};

/**
 * Draws a canvas every frame while it can be seen, and only then: it stops off screen,
 * in a hidden tab, and for a reader who asks for less motion draws one still frame
 * (again when its size changes). Sharp on every display: the canvas is sized by the
 * device pixel ratio and drawn in CSS pixels. `t` is seconds since it started. Returns
 * the ref to put on the canvas. Drawn again when the theme changes.
 */
export type Ambience = {
  /** At most this many frames a second: what drifts slowly is drawn as often as it shows. */
  fps?: number;
  /** Pixels drawn per CSS pixel, of the device's: soft light needs fewer than a line does. */
  resolution?: number;
};

// Canvases drawn behind an open modal dialog are covered: they wait until it closes. One
// observer for the page; it calls back only when a dialog opened, closed, came or went.
const waiting = new Set<() => void>();
let watching: MutationObserver | null = null;
function onModal(change: () => void) {
  waiting.add(change);
  if (!watching && typeof MutationObserver !== 'undefined') {
    watching = new MutationObserver((changes) => {
      if (changes.some(touchesDialog)) waiting.forEach((f) => f());
    });
    watching.observe(document.body, {
      subtree: true,
      childList: true,
      attributes: true,
      attributeFilter: ['open'],
    });
  }
  return () => {
    waiting.delete(change);
    if (!waiting.size) {
      watching?.disconnect();
      watching = null;
    }
  };
}
/** Whether a change is a dialog's: its `open`, or a dialog added or removed (one removed
 * while open closes it without a word to its `open`). */
export function touchesDialog(change: MutationRecord): boolean {
  if (change.type === 'attributes') return true;
  const has = (node: Node) =>
    node.nodeName === 'DIALOG' ||
    (node instanceof Element && node.querySelector('dialog') !== null);
  return [...change.addedNodes].some(has) || [...change.removedNodes].some(has);
}

/** Whether `el` is under a modal dialog it is not in. */
function covered(el: Element) {
  for (const dialog of document.querySelectorAll('dialog[open]')) {
    if (dialog.matches(':modal') && !dialog.contains(el)) return true;
  }
  return false;
}

export function useAmbient(
  draw: (frame: Frame) => void,
  deps: readonly unknown[] = [],
  { fps = 60, resolution = 1 }: Ambience = {},
) {
  // Drawn again in a theme's colours when it changes (a still frame included).
  const { key: theme } = useTheme();
  const paint = useRef(draw);
  useLayoutEffect(() => {
    paint.current = draw;
  });
  const box = useRef<HTMLCanvasElement | null>(null);
  // Set when the canvas appears, which may be after the first render.
  const [shown, setShown] = useState<HTMLCanvasElement | null>(null);
  const attach = useCallback((element: HTMLCanvasElement | null) => {
    box.current = element;
    setShown(element);
  }, []);
  useEffect(() => {
    const el = box.current;
    const ctx = el?.getContext?.('2d');
    if (!el || !ctx) return;
    let width = 0;
    let height = 0;
    let frame = 0;
    let visible = true;
    const start = performance.now();
    let paintedAt = start;
    const still = prefersReducedMotion();

    const once = (now: number) => {
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.clearRect(0, 0, el.width, el.height);
      const ratio = el.width / Math.max(width, 1);
      ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
      paint.current({ ctx, width, height, t: still ? 0 : (now - start) / 1000, still });
      paintedAt = now;
    };
    const every = 1000 / fps;
    let last = -Infinity;
    const loop = () => {
      const now = performance.now();
      // Within a frame's time of the last one drawn, this one is skipped.
      if (now - last >= every - 1) {
        last = now;
        once(now);
      }
      frame = requestAnimationFrame(loop);
    };
    const run = () => {
      cancelAnimationFrame(frame);
      if (width <= 0 || height <= 0) return;
      if (still) once(performance.now());
      else if (visible && !document.hidden && !covered(el)) frame = requestAnimationFrame(loop);
    };
    const size = () => {
      const box = el.getBoundingClientRect();
      const ratio = Math.min(window.devicePixelRatio || 1, 2) * resolution;
      const pixelsWide = Math.round(box.width * ratio);
      const pixelsHigh = Math.round(box.height * ratio);
      if (
        width === box.width &&
        height === box.height &&
        el.width === pixelsWide &&
        el.height === pixelsHigh
      )
        return;
      width = box.width;
      height = box.height;
      cancelAnimationFrame(frame);
      if (width <= 0 || height <= 0) return;
      if (el.width !== pixelsWide) el.width = pixelsWide;
      if (el.height !== pixelsHigh) el.height = pixelsHigh;
      const now = performance.now();
      // Resizing clears the bitmap even while the animation is paused behind a
      // dialog. Restore it synchronously at its paused phase, without starting a loop.
      once(!visible || document.hidden || covered(el) ? paintedAt : now);
      last = now;
      if (!still) run();
    };
    const resized = new ResizeObserver(size);
    resized.observe(el);
    const seen = new IntersectionObserver(([entry]) => {
      visible = entry.isIntersecting;
      run();
    });
    seen.observe(el);
    document.addEventListener('visibilitychange', run);
    const leave = onModal(run);
    size();
    return () => {
      cancelAnimationFrame(frame);
      resized.disconnect();
      seen.disconnect();
      document.removeEventListener('visibilitychange', run);
      leave();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shown, fps, resolution, theme, ...deps]);
  return attach;
}
