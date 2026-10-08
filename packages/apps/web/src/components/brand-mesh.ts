/** The brand mark's mesh (public/brand-mark.svg), for what draws it. */
export const MESH =
  'M53.78 58.90L69.35 69.07M53.78 58.90L65.62 39.74M65.62 39.74L81.52 32.39M81.52 32.39L102.89 38.17M99.64 55.02L102.89 38.17M69.35 69.07L99.64 55.02M129.61 28.98L148.07 35.56M148.07 35.56L152.78 56.34M126.40 69.55L152.78 56.34M99.64 55.02L126.40 69.55M102.89 38.17L129.61 28.98M33.12 109.53L21.33 91.19M21.33 91.19L28.40 74.99M28.40 74.99L53.78 58.90M60.56 97.85L69.35 69.07M33.12 109.53L60.56 97.85M184.37 74.19L186.64 95.96M186.64 95.96L153.32 120.79M122.03 100.40L153.32 120.79M126.40 69.55L122.03 100.40M152.78 56.34L184.37 74.19M23.79 144.61L33.12 109.53M85.28 117.96L60.56 97.85M76.69 152.33L85.28 117.96M76.69 152.33L41.56 163.17M41.56 163.17L23.79 144.61M85.28 117.96L122.03 100.40M153.32 120.79L148.15 163.50M148.15 163.50L112.79 180.74M112.79 180.74L76.69 152.33';

type Line = { x1: number; y1: number; x2: number; y2: number; order: number };

// From the mark's middle outward, so the mesh grows as knowledge joins up.
const CENTRE = { x: 104, y: 100 };
export const LINES: Line[] = MESH.split('M')
  .filter(Boolean)
  .map((part) => {
    const [a, b] = part.split('L').map((p) => p.trim().split(/\s+/).map(Number));
    return { x1: a[0], y1: a[1], x2: b[0], y2: b[1], order: 0 };
  })
  .map((l) => ({ ...l, d: Math.hypot((l.x1 + l.x2) / 2 - CENTRE.x, (l.y1 + l.y2) / 2 - CENTRE.y) }))
  .sort((p, q) => p.d - q.d)
  .map((l, order) => ({ x1: l.x1, y1: l.y1, x2: l.x2, y2: l.y2, order }));

export const NODES = [
  ...new Map(
    LINES.flatMap((l) => [
      [`${l.x1},${l.y1}`, { x: l.x1, y: l.y1, order: l.order }],
      [`${l.x2},${l.y2}`, { x: l.x2, y: l.y2, order: l.order }],
    ]),
  ).values(),
] as { x: number; y: number; order: number }[];
