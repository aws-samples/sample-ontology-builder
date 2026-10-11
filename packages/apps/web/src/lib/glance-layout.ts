import { forceCollide, forceSimulation, forceX, forceY, type SimulationNodeDatum } from 'd3-force';

type GlanceNode = { id: string; x: number; y: number; r: number; concept: boolean };
type Position = { x: number; y: number; r: number };
type Body = Position & SimulationNodeDatum & { id: string; anchorX: number; anchorY: number };

/**
 * Fit the graph to the preview's shape, then separate markers in screen pixels. Anchors
 * keep the full graph's neighbourhoods together without shrinking their gaps back down.
 * Run only when the graph or the canvas size changes.
 */
export function layoutGlance(
  nodes: readonly GlanceNode[],
  width: number,
  height: number,
): Map<string, Position> {
  if (!nodes.length) return new Map();
  const pad = Math.min(18, width / 2, height / 2);
  const innerWidth = Math.max(1, width - pad * 2);
  const innerHeight = Math.max(1, height - pad * 2);
  const xs = nodes.map((n) => n.x);
  const ys = nodes.map((n) => n.y);
  const minX = Math.min(...xs);
  const maxX = Math.max(...xs);
  const minY = Math.min(...ys);
  const maxY = Math.max(...ys);
  const spanX = Math.max(120, maxX - minX);
  const spanY = Math.max(80, maxY - minY);
  const k = Math.min(1, innerWidth / spanX, innerHeight / spanY);
  // A small graph keeps its proportions; a busy one uses the available width and height.
  const spread = Math.min(1, (nodes.length - 1) / 24);
  const kx = k + (innerWidth / spanX - k) * spread;
  const ky = k + (innerHeight / spanY - k) * spread;
  const bodies: Body[] = nodes.map((n) => {
    const x = width / 2 + (n.x - (minX + maxX) / 2) * kx;
    const y = height / 2 + (n.y - (minY + maxY) / 2) * ky;
    return { id: n.id, x, y, r: Math.max(n.concept ? 7 : 5, n.r * k), anchorX: x, anchorY: y };
  });
  // Leave room around each light, easing the gap only when the viewport cannot hold it.
  const area = bodies.reduce((sum, n) => sum + Math.PI * (n.r + 4) ** 2, 0);
  const spacing = Math.min(1, Math.sqrt((innerWidth * innerHeight * 0.65) / area));
  const simulation = forceSimulation(bodies)
    .force('x', forceX<Body>((n) => n.anchorX).strength(0.04))
    .force('y', forceY<Body>((n) => n.anchorY).strength(0.04))
    .force('collide', forceCollide<Body>((n) => (n.r + 4) * spacing).iterations(2))
    .alphaDecay(0.1)
    .velocityDecay(0.6)
    .stop();
  for (let i = 0; i < 48; i++) {
    simulation.tick();
    for (const n of bodies) {
      const x = Math.max(pad, Math.min(width - pad, n.x));
      const y = Math.max(pad, Math.min(height - pad, n.y));
      if (x !== n.x) n.vx = 0;
      if (y !== n.y) n.vy = 0;
      n.x = x;
      n.y = y;
    }
  }
  return new Map(bodies.map((n) => [n.id, { x: n.x, y: n.y, r: n.r }]));
}
