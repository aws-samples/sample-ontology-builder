import { useMemo } from 'react';
import { conceptGraph } from '../../lib/concept-graph';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { laneOf } from '../../lib/knowledge-map';
import { useGraphLayout } from '../../lib/use-graph-layout';

/** The knowledge graph in miniature: the same concepts, lines and tables, no words. */
export function MiniGraph({
  snapshot,
  recent,
}: {
  snapshot: KnowledgeSnapshot;
  /** Nodes that are new lately, lit. */
  recent?: Map<string, 'added' | 'changed'>;
}) {
  const graph = useMemo(() => conceptGraph(snapshot, snapshot.tables), [snapshot]);
  const layout = useGraphLayout(graph, snapshot.tables);
  const tables = new Map(snapshot.tables.map((t) => [t.id, t]));
  // Until the layout has settled, the space it will be drawn in.
  if (!layout) return <svg className="mini-graph" aria-hidden="true" />;
  const { x, y, width, height } = layout.bounds;
  return (
    <svg className="mini-graph" viewBox={`${x} ${y} ${width} ${height}`} aria-hidden="true">
      {layout.edges.map((edge) => (
        <line
          key={edge.id}
          data-kind={edge.kind}
          x1={edge.source.x}
          y1={edge.source.y}
          x2={edge.target.x}
          y2={edge.target.y}
        />
      ))}
      {layout.nodes.map((node) =>
        node.kind === 'concept' ? (
          <circle
            key={node.id}
            cx={node.x}
            cy={node.y}
            r={node.r}
            data-recent={recent?.get(node.id)}
          />
        ) : node.kind === 'table' ? (
          <rect
            key={node.id}
            x={node.x - 9}
            y={node.y - 9}
            width={18}
            height={18}
            rx={5}
            data-lane={laneOf(tables.get(node.ref)!)}
            data-recent={recent?.get(node.id)}
          />
        ) : (
          <circle
            key={node.id}
            cx={node.x}
            cy={node.y}
            r={7}
            data-kind="term"
            data-recent={recent?.get(node.id)}
          />
        ),
      )}
    </svg>
  );
}
