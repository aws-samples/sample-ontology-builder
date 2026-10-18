import { useEffect, useMemo, useState } from 'react';
import {
  assembleLayout,
  prepareLayout,
  type ConceptGraph,
  type DocumentSource,
  type GraphLayout,
} from './concept-graph';
import { settle } from './graph-settle';

const canWork = typeof Worker !== 'undefined';

/**
 * The knowledge graph laid out, the force layout run in a worker so the page does not
 * stop while it settles (hundreds of milliseconds for a large knowledge). Undefined until
 * the first layout has come; while a new one settles, the one before is kept. Where no
 * worker can run (or it fails), the same layout runs here.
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
  useEffect(() => {
    if (!canWork) return;
    let active = true;
    const worker = new Worker(new URL('./graph-layout.worker.ts', import.meta.url), {
      type: 'module',
    });
    const done = (positions: number[]) => {
      if (!active) return;
      setWorked(assembleLayout(prepared, positions));
      worker.terminate();
    };
    worker.onmessage = (event: MessageEvent<number[]>) => done(event.data);
    worker.onerror = () => done(settle(prepared.nodes, prepared.links));
    worker.postMessage({
      nodes: prepared.nodes.map(({ id, kind, r, x, y }) => ({ id, kind, r, x, y })),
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
