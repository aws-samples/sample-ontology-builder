import type { Lane } from '../../lib/knowledge-map';

/**
 * A project's own small knowledge graph, the same every time for the same project: a
 * concept at its hub, tables around it in their lanes' hues, joined as the graph joins them.
 */
export type ProjectMesh = {
  /** `lane` null: the hub, a concept; else a table `w` wide. */
  nodes: { x: number; y: number; w: number; lane: Lane | null; order: number }[];
  /** Ordered from the hub outward, so the graph draws in as knowledge joins up. */
  links: { x1: number; y1: number; x2: number; y2: number; d: string; order: number }[];
};

const LANES: Lane[] = ['event', 'snapshot', 'reference'];

export const MESH_WIDTH = 320;
export const MESH_HEIGHT = 96;

// FNV-1a, then mulberry32: a few stable numbers from a project's id.
function seeded(id: string) {
  let h = 2166136261;
  for (let i = 0; i < id.length; i++) h = Math.imul(h ^ id.charCodeAt(i), 16777619);
  let a = h >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/**
 * Nodes scattered one to a cell of a 6×2 grid (so they never bunch), each joined to its
 * two nearest. Which node is the hub, and where each sits in its cell, is the project's.
 */
export function projectMesh(id: string): ProjectMesh {
  const next = seeded(id);
  const cols = 6;
  const rows = 2;
  const cw = MESH_WIDTH / cols;
  const ch = MESH_HEIGHT / rows;
  const points = Array.from({ length: cols * rows }, (_, i) => ({
    x: (i % cols) * cw + cw * (0.2 + next() * 0.6),
    y: Math.floor(i / cols) * ch + ch * (0.22 + next() * 0.56),
  }));
  const hub = Math.floor(next() * points.length);
  const far = points.map((p) => Math.hypot(p.x - points[hub].x, p.y - points[hub].y));
  const pairs = new Map<string, [number, number]>();
  points.forEach((p, i) => {
    points
      .map((q, j) => ({ j, d: Math.hypot(p.x - q.x, p.y - q.y) }))
      .filter((n) => n.j !== i)
      .sort((m, n) => m.d - n.d)
      .slice(0, 2)
      .forEach(({ j }) => pairs.set(i < j ? `${i}-${j}` : `${j}-${i}`, i < j ? [i, j] : [j, i]));
  });
  // Nearest neighbours can leave islands; join each to the rest by its shortest link.
  const group = points.map((_, i) => i);
  const root = (i: number): number => (group[i] === i ? i : (group[i] = root(group[i])));
  pairs.forEach(([i, j]) => (group[root(i)] = root(j)));
  for (;;) {
    const apart = points.flatMap((p, i) =>
      points
        .map((q, j) => ({ i, j, d: Math.hypot(p.x - q.x, p.y - q.y) }))
        .filter((n) => n.i < n.j && root(n.i) !== root(n.j)),
    );
    if (apart.length === 0) break;
    const { i, j } = apart.reduce((m, n) => (n.d < m.d ? n : m));
    pairs.set(`${i}-${j}`, [i, j]);
    group[root(i)] = root(j);
  }
  const reach = (i: number, j: number) => Math.min(far[i], far[j]);
  const links = [...pairs.values()]
    .sort(([a, b], [c, d]) => reach(a, b) - reach(c, d))
    .map(([i, j], order) => {
      const [a, b] = [points[i], points[j]];
      // A slight bow, the way the graph's joins curve, to one side or the other.
      const bow = (next() - 0.5) * 0.36;
      const cx = (a.x + b.x) / 2 - (b.y - a.y) * bow;
      const cy = (a.y + b.y) / 2 + (b.x - a.x) * bow;
      const at = (n: number) => n.toFixed(1);
      return {
        x1: a.x,
        y1: a.y,
        x2: b.x,
        y2: b.y,
        d: `M${at(a.x)} ${at(a.y)}Q${at(cx)} ${at(cy)} ${at(b.x)} ${at(b.y)}`,
        order,
      };
    });
  const rank = [...far.keys()].sort((i, j) => far[i] - far[j]);
  const nodes = points.map((p, i) => ({
    ...p,
    w: 12 + Math.round(next() * 10),
    lane: i === hub ? null : LANES[Math.floor(next() * LANES.length)],
    order: rank.indexOf(i),
  }));
  return { nodes, links };
}
