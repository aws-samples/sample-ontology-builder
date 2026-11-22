import { useEffect, useMemo, useRef, useState } from 'react';
import {
  assembleLayout,
  prepareLayout,
  type ConceptGraph,
  type DocumentSource,
  type GraphLayout,
  type PreparedLayout,
} from './concept-graph';
import { settle } from './graph-settle';

const canWork = typeof Worker !== 'undefined';

/** Where the nodes on screen are, and the frame they are seen in. */
type Placed = { at: Map<string, { x: number; y: number }>; bounds: GraphLayout['bounds'] };

/**
 * The next layout grown from the one on screen. When most of its nodes are already
 * drawn (a node opened with its neighbours, or closed again), they keep their places
 * and frame, and only the new ones are laid out, starting beside the nodes they link
 * to. A mostly new graph (another filter or perspective) is laid out afresh.
 */
export function grow(
  prepared: PreparedLayout,
  placed: Placed | undefined,
): { prepared: PreparedLayout; bounds?: GraphLayout['bounds'] } {
  if (!placed) return { prepared };
  const kept = prepared.nodes.filter((node) => placed.at.has(node.id)).length;
  if (!kept || kept * 2 < prepared.nodes.length) return { prepared };
  const near = new Map<string, string[]>();
  for (const { source, target } of prepared.links) {
    near.set(source, [...(near.get(source) ?? []), target]);
    near.set(target, [...(near.get(target) ?? []), source]);
  }
  let added = 0;
  const nodes = prepared.nodes.map((node) => {
    const at = placed.at.get(node.id);
    if (at) return { ...node, x: at.x, y: at.y, fixed: true };
    const anchors = (near.get(node.id) ?? []).flatMap((id) => {
      const p = placed.at.get(id);
      return p ? [p] : [];
    });
    if (!anchors.length) return node;
    // Around what it links to, each new node at its own angle so none start on another.
    const angle = added++ * 2.399963;
    return {
      ...node,
      x: anchors.reduce((sum, p) => sum + p.x, 0) / anchors.length + 48 * Math.cos(angle),
      y: anchors.reduce((sum, p) => sum + p.y, 0) / anchors.length + 48 * Math.sin(angle),
    };
  });
  return { prepared: { ...prepared, nodes }, bounds: placed.bounds };
}

/**
 * The knowledge graph laid out, the force layout run in a worker so the page does not
 * stop while it settles (hundreds of milliseconds for a large knowledge). Undefined until
 * the first layout has come; while a new one settles, the one before is kept. Where no
 * worker can run (or it fails), the same layout runs here. A change that keeps most of
 * the graph keeps it where it was (`grow`): opening a node does not move the others.
 */
export function useGraphLayout(
  graph: ConceptGraph,
  tables: Parameters<typeof prepareLayout>[1],
  documents?: DocumentSource[],
): GraphLayout | undefined {
  const prepared = useMemo(
    () => prepareLayout(graph, tables, documents),
    [graph, tables, documents],
  );
  const here = useMemo(
    () => (canWork ? undefined : assembleLayout(prepared, settle(prepared.nodes, prepared.links))),
    [prepared],
  );
  const [worked, setWorked] = useState<GraphLayout>();
  const placed = useRef<Placed>(undefined);
  useEffect(() => {
    if (!canWork) return;
    let active = true;
    const next = grow(prepared, placed.current);
    const worker = new Worker(new URL('./graph-layout.worker.ts', import.meta.url), {
      type: 'module',
    });
    const done = (positions: number[]) => {
      if (!active) return;
      const layout = assembleLayout(next.prepared, positions);
      if (next.bounds) layout.bounds = next.bounds;
      // Every place a node has had is remembered: one closed and opened again returns there.
      const at = new Map(next.bounds ? placed.current?.at : undefined);
      for (const node of layout.nodes) at.set(node.id, { x: node.x, y: node.y });
      placed.current = { at, bounds: layout.bounds };
      setWorked(layout);
      worker.terminate();
    };
    worker.onmessage = (event: MessageEvent<number[]>) => done(event.data);
    worker.onerror = () => done(settle(next.prepared.nodes, next.prepared.links));
    worker.postMessage({
      nodes: next.prepared.nodes.map(({ id, kind, r, x, y, fixed }) =>
        fixed ? { id, kind, r, x, y, fixed } : { id, kind, r, x, y },
      ),
      links: prepared.links.map(({ source, target, kind }) => ({ source, target, kind })),
    });
    return () => {
      active = false;
      worker.terminate();
    };
  }, [prepared]);
  // Keep positions while the worker settles, but never keep objects removed from
  // the current read (a filter, page change or permission revocation).
  return useMemo(() => {
    if (here) return here;
    if (!worked) return undefined;
    const ids = new Set(prepared.nodes.map((node) => node.id));
    if (worked.nodes.every((node) => ids.has(node.id))) return worked;
    return {
      ...worked,
      nodes: worked.nodes.filter((node) => ids.has(node.id)),
      edges: worked.edges.filter((edge) => ids.has(edge.source.id) && ids.has(edge.target.id)),
    };
  }, [here, worked, prepared]);
}
