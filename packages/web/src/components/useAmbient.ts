import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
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
 * the ref to put on the canvas.
 */
export function useAmbient(draw: (frame: Frame) => void, deps: readonly unknown[] = []) {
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
    const still = prefersReducedMotion();

    const once = (now: number) => {
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.clearRect(0, 0, el.width, el.height);
      const ratio = el.width / Math.max(width, 1);
      ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
      paint.current({ ctx, width, height, t: still ? 0 : (now - start) / 1000, still });
    };
    const loop = (now: number) => {
      once(now);
      frame = requestAnimationFrame(loop);
    };
    const run = () => {
      cancelAnimationFrame(frame);
      if (still) once(performance.now());
      else if (visible && !document.hidden) frame = requestAnimationFrame(loop);
    };
    const size = () => {
      const box = el.getBoundingClientRect();
      const ratio = Math.min(window.devicePixelRatio || 1, 2);
      width = box.width;
      height = box.height;
      el.width = Math.round(width * ratio);
      el.height = Math.round(height * ratio);
      run();
    };
    const resized = new ResizeObserver(size);
    resized.observe(el);
    const seen = new IntersectionObserver(([entry]) => {
      visible = entry.isIntersecting;
      run();
    });
    seen.observe(el);
    document.addEventListener('visibilitychange', run);
    size();
    return () => {
      cancelAnimationFrame(frame);
      resized.disconnect();
      seen.disconnect();
      document.removeEventListener('visibilitychange', run);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shown, ...deps]);
  return attach;
}
