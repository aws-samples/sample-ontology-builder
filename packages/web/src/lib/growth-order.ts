/**
 * The order in which a graph grows into view: knowledge spreading from what is most known.
 * It starts at the most connected node and reaches out along edges, breadth first, so
 * every node after the first arrives from a neighbour already shown; separate parts grow
 * from their own most connected node, in turn. What was learned lately comes last in its
 * part, so it arrives as the newest. Each node gets the time it arrives (seconds), and each
 * edge the node it grows from.
 */
export type Grown = {
  born: Map<string, number>;
  /** For each edge (by index), the end it grows from: 'a' or 'b'. */
  from: ('a' | 'b')[];
  /** When the whole graph has arrived. */
  done: number;
};

export function growthOrder(
  ids: string[],
  edges: [string, string][],
  lit: ReadonlySet<string> = new Set(),
  { step = 0.07, most = 1.6 }: { step?: number; most?: number } = {},
): Grown {
  const around = new Map(ids.map((id) => [id, [] as string[]]));
  for (const [a, b] of edges) {
    around.get(a)?.push(b);
    around.get(b)?.push(a);
  }
  const degree = (id: string) => around.get(id)?.length ?? 0;
  const order: string[] = [];
  const seen = new Set<string>();
  // Parts in order of their most connected node; ties by id, so the growth is the same
  // every time the same knowledge is drawn.
  const seeds = [...ids].sort((x, y) => degree(y) - degree(x) || x.localeCompare(y));
  for (const seed of seeds) {
    if (seen.has(seed)) continue;
    seen.add(seed);
    const queue = [seed];
    const later: string[] = [];
    while (queue.length) {
      const id = queue.shift()!;
      (lit.has(id) && id !== seed ? later : order).push(id);
      const next = (around.get(id) ?? [])
        .filter((n) => !seen.has(n))
        .sort((x, y) => degree(y) - degree(x) || x.localeCompare(y));
      for (const n of next) {
        seen.add(n);
        queue.push(n);
      }
    }
    order.push(...later);
  }
  // Evenly in time, but never longer than `most` in all.
  const gap = order.length > 1 ? Math.min(step, most / (order.length - 1)) : 0;
  const born = new Map(order.map((id, i) => [id, i * gap]));
  const from = edges.map(([a, b]) => ((born.get(a) ?? 0) <= (born.get(b) ?? 0) ? 'a' : 'b'));
  return { born, from, done: Math.max(0, (order.length - 1) * gap) };
}
