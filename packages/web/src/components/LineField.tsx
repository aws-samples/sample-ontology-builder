import { useAmbient, type Frame } from './useAmbient';

/** A point of the field: where it rests (0–1 of the box), how far and how slowly it drifts. */
export type FieldNode = {
  x: number;
  y: number;
  ax: number;
  ay: number;
  period: number;
  phase: number;
  size: number;
  pearl: boolean;
};

// One node per this many square pixels, never more than MAX_NODES: as dense on a phone
// as on a wide screen, and the pairs to measure stay a few thousand.
const AREA_PER_NODE = 13_000;
const MAX_NODES = 140;

/** A small seeded generator (mulberry32): the same field on every load and every mount. */
function seeded(seed: number) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** The field's nodes, always the same ones in the same order; a smaller box takes the first. */
export const FIELD: FieldNode[] = (() => {
  const next = seeded(0x6b6e6f72);
  return Array.from({ length: MAX_NODES }, () => ({
    x: next(),
    y: next(),
    ax: 24 + next() * 36,
    ay: 20 + next() * 24,
    period: 44 + next() * 56,
    phase: next() * Math.PI * 2,
    size: 1 + next() * 1.6,
    pearl: next() > 0.62,
  }));
})();

/** How many nodes a box of this size shows. */
export const nodeCount = (width: number, height: number) =>
  Math.min(MAX_NODES, Math.floor((width * height) / AREA_PER_NODE));

/**
 * Where a node is at time `t` (seconds of the wall clock): a slow loop around where it
 * rests, under a dozen pixels a second. Time is the clock's, not the mount's, so the field
 * drawn again (the landing giving way to "signing in") continues where it was.
 */
export function nodeAt(node: FieldNode, t: number, width: number, height: number) {
  const turn = (t / node.period) * Math.PI * 2 + node.phase;
  return {
    x: node.x * width + Math.cos(turn) * node.ax,
    y: node.y * height + Math.sin(turn * 1.3) * node.ay,
  };
}

/** The farthest two nodes are joined across, in pixels: closer, the line is brighter. */
export const linkReach = (width: number) => Math.min(150, width / 8);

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
const METAL = '126 186 201';
const PEARL = '184 202 209';

function paint({ ctx, width, height }: Frame) {
  const t = Date.now() / 1000;
  const nodes = FIELD.slice(0, nodeCount(width, height));
  const points = nodes.map((n) => nodeAt(n, t, width, height));
  ctx.lineWidth = 0.7;
  for (const { a, b, strength } of links(points, linkReach(width))) {
    ctx.strokeStyle = `rgb(${nodes[a].pearl ? PEARL : METAL} / ${strength * 0.52})`;
    ctx.beginPath();
    ctx.moveTo(points[a].x, points[a].y);
    ctx.lineTo(points[b].x, points[b].y);
    ctx.stroke();
  }
  nodes.forEach((n, i) => {
    ctx.fillStyle = `rgb(${n.pearl ? PEARL : METAL} / 0.8)`;
    ctx.beginPath();
    ctx.arc(points[i].x, points[i].y, n.size, 0, Math.PI * 2);
    ctx.fill();
  });
}

/**
 * Points of knowledge drifting slowly over the backdrop, joined by a fine line whenever
 * two come near: the picture behind the entry screens. Decoration only (aria-hidden); one
 * still frame for a reader who asks for less motion (useAmbient).
 */
export function LineField() {
  // A node moves a few pixels a second: thirty frames a second are smooth for it, and the
  // lines are drawn at the display's own sharpness.
  const canvas = useAmbient(paint, [], { fps: 30 });
  return <canvas ref={canvas} className="line-field" aria-hidden="true" />;
}
