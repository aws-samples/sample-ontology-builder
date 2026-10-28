import type { Lane } from '../../lib/knowledge-map';

/**
 * A decorative constellation seeded by project identity, not a count of its knowledge.
 * Projected depth gives each cover a stable, distinct arrangement.
 */
export type ProjectMesh = {
  /** `lane` supplies a color; the central light has no lane. */
  nodes: { x: number; y: number; r: number; depth: number; lane: Lane | null; order: number }[];
  /** Ordered from the hub outward, so the graph draws in as knowledge joins up. */
  links: { x1: number; y1: number; x2: number; y2: number; d: string; order: number }[];
};

const LANES: Lane[] = ['event', 'snapshot', 'reference'];

export const MESH_WIDTH = 320;
export const MESH_HEIGHT = 112;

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
 * A tilted volume of lights, connected to their nearest neighbours. A central hub
 * anchors the constellation; the existing shortest bridges keep it connected.
 */
export function projectMesh(id: string): ProjectMesh {
  const next = seeded(id);
  const phase = next() * Math.PI * 2;
  const points = [
    { x: 172 + next() * 12, y: 46 + next() * 8, depth: 1 },
    ...Array.from({ length: 18 }, (_, i) => {
      const latitude = 1 - (2 * (i + 0.5)) / 18;
      const ring = Math.sqrt(1 - latitude * latitude);
      const angle = i * 2.399963 + phase;
      const x = Math.cos(angle) * ring;
      const z = Math.sin(angle) * ring;
      return {
        x: 172 + x * 112 + z * 22,
        y: 52 + latitude * 35 + z * 13,
        depth: (z + 1) / 2,
      };
    }),
  ];
  const hub = 0;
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
    r: 1.5 + p.depth * 1.2,
    lane: i === hub ? null : LANES[Math.floor(next() * LANES.length)],
    order: rank.indexOf(i),
  }));
  return { nodes, links };
}
