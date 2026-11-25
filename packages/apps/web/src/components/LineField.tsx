import { useCallback, useEffect, useRef } from 'react';
import { useAmbient, type Frame } from './useAmbient';
import { rgbToken } from '../lib/theme';

/** A point of the field: where it is, how it moves, how large and which light it is. */
export type FieldNode = {
  x: number;
  y: number;
  vx: number;
  vy: number;
  size: number;
  pearl: boolean;
};

/** Where the pointer is over the field, in its pixels; far away when it is not over it. */
export type Pointer = { x: number; y: number };

// One node per this many square pixels, never more than MAX_NODES: as dense on a phone
// as on a wide screen, and the pairs to measure stay a few thousand.
const AREA_PER_NODE = 13_000;
const MAX_NODES = 140;
/** How near the pointer pushes points away, and how hard at its centre. */
export const POINTER_REACH = 170;
const PUSH = 3.2;
const AWAY: Pointer = { x: -9999, y: -9999 };

/** How many nodes a box of this size shows. */
export const nodeCount = (width: number, height: number) =>
  Math.min(MAX_NODES, Math.floor((width * height) / AREA_PER_NODE));

/** The farthest two nodes are joined across, in pixels: closer, the line is brighter. */
export const linkReach = (width: number) => Math.min(150, width / 8);

/** A box's nodes, scattered over all of it, each drifting its own slow way. */
export function scatter(width: number, height: number, random: () => number = Math.random) {
  return Array.from({ length: nodeCount(width, height) }, () => ({
    x: random() * width,
    y: random() * height,
    vx: (random() - 0.5) * 0.35,
    vy: (random() - 0.5) * 0.35,
    size: random() * 1.8 + 1,
    pearl: random() > 0.62,
  }));
}

/**
 * One frame of the field: a node turns back at the box's edge, is pushed away from the
 * pointer (the nearer, the harder), and drifts on.
 */
export function step(nodes: FieldNode[], width: number, height: number, pointer: Pointer) {
  for (const n of nodes) {
    if (n.x < 0 || n.x > width) n.vx = -n.vx;
    if (n.y < 0 || n.y > height) n.vy = -n.vy;
    const dx = pointer.x - n.x;
    const dy = pointer.y - n.y;
    const d = Math.hypot(dx, dy);
    if (d > 0 && d < POINTER_REACH) {
      const push = ((POINTER_REACH - d) / POINTER_REACH) * PUSH;
      n.x -= (dx / d) * push;
      n.y -= (dy / d) * push;
    }
    n.x += n.vx;
    n.y += n.vy;
  }
}

/** Each pair of points near enough to join, with how strongly (1 touching, 0 at the reach). */
export function links(points: { x: number; y: number }[], reach: number) {
  const limit = reach * reach;
  const found: { a: number; b: number; strength: number }[] = [];
  for (let a = 0; a < points.length; a++) {
    for (let b = a + 1; b < points.length; b++) {
      const d = (points[a].x - points[b].x) ** 2 + (points[a].y - points[b].y) ** 2;
      if (d < limit) found.push({ a, b, strength: 1 - d / limit });
    }
  }
  return found;
}

// The backdrop's own lights (tokens.css --metal-rgb, --pearl-rgb).
const METAL = () => rgbToken('metal');
const PEARL = () => rgbToken('pearl');

function paint(nodes: FieldNode[], pointer: Pointer, { ctx, width }: Frame) {
  for (const { a, b, strength } of links(nodes, linkReach(width))) {
    const near = Math.hypot(nodes[a].x - pointer.x, nodes[a].y - pointer.y) < POINTER_REACH;
    ctx.strokeStyle = `rgb(${near || nodes[a].pearl ? PEARL() : METAL()} / ${strength * 0.55})`;
    ctx.lineWidth = near ? 1.1 : 0.7;
    ctx.beginPath();
    ctx.moveTo(nodes[a].x, nodes[a].y);
    ctx.lineTo(nodes[b].x, nodes[b].y);
    ctx.stroke();
  }
  for (const n of nodes) {
    ctx.fillStyle = `rgb(${n.pearl ? PEARL() : METAL()} / 0.9)`;
    ctx.beginPath();
    ctx.arc(n.x, n.y, n.size, 0, Math.PI * 2);
    ctx.fill();
  }
  ctx.canvas.dataset.nodes = String(nodes.length);
}

/**
 * Points of knowledge drifting over the whole screen, joined by a fine line whenever two
 * come near, and making way for the pointer: the picture behind the entry screens.
 * Decoration only (aria-hidden); one still frame for a reader who asks for less motion
 * (useAmbient).
 */
export function LineField() {
  const nodes = useRef<FieldNode[]>([]);
  const size = useRef({ width: 0, height: 0 });
  const pointer = useRef<Pointer>(AWAY);
  const element = useRef<HTMLCanvasElement | null>(null);
  const canvas = useAmbient(
    (frame) => {
      if (frame.width !== size.current.width || frame.height !== size.current.height) {
        size.current = { width: frame.width, height: frame.height };
        nodes.current = scatter(frame.width, frame.height);
      }
      if (!frame.still) step(nodes.current, frame.width, frame.height, pointer.current);
      paint(nodes.current, pointer.current, frame);
    },
    [],
    { fps: 60 },
  );
  useEffect(() => {
    const move = (e: PointerEvent) => {
      const r = element.current?.getBoundingClientRect();
      if (r) pointer.current = { x: e.clientX - r.left, y: e.clientY - r.top };
    };
    const leave = () => {
      pointer.current = AWAY;
    };
    window.addEventListener('pointermove', move);
    document.documentElement.addEventListener('pointerleave', leave);
    return () => {
      window.removeEventListener('pointermove', move);
      document.documentElement.removeEventListener('pointerleave', leave);
    };
  }, []);
  const attach = useCallback(
    (el: HTMLCanvasElement | null) => {
      element.current = el;
      canvas(el);
    },
    [canvas],
  );
  return <canvas ref={attach} className="line-field" aria-hidden="true" />;
}
