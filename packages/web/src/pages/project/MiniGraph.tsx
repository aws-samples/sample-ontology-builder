import { useMemo } from 'react';
import { conceptGraph, layoutGraph } from '../../lib/concept-graph';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { laneOf } from '../../lib/knowledge-map';

/** The knowledge graph in miniature: the same concepts, lines and tables, no words. */
export function MiniGraph({
  snapshot,
  recent,
}: {
  snapshot: KnowledgeSnapshot;
  /** Nodes that are new lately, lit. */
  recent?: Set<string>;
}) {
  const layout = useMemo(
    () => layoutGraph(conceptGraph(snapshot, snapshot.tables), snapshot.tables),
    [snapshot],
  );
  const tables = new Map(snapshot.tables.map((t) => [t.id, t]));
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
            data-recent={recent?.has(node.id) || undefined}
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
            data-recent={recent?.has(node.id) || undefined}
          />
        ) : (
          <circle
            key={node.id}
            cx={node.x}
            cy={node.y}
            r={7}
            data-kind="term"
            data-recent={recent?.has(node.id) || undefined}
          />
        ),
      )}
    </svg>
  );
}
