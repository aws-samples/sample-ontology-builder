import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { NODE_HEIGHT, NODE_WIDTH, joinPath, layoutMap } from '../../lib/knowledge-map';

/** The knowledge map in miniature: the same lanes and lines, no words. */
export function MiniMap({ snapshot }: { snapshot: KnowledgeSnapshot }) {
  const layout = layoutMap(snapshot.tables, snapshot.joins);
  const at = new Map(layout.nodes.map((n) => [n.table.id, n]));
  return (
    <svg
      className="mini-map"
      viewBox={`-20 40 ${layout.width + 40} ${layout.height - 20}`}
      aria-hidden="true"
    >
      {snapshot.joins.map((join) => {
        const child = at.get(join.child_table);
        const parent = at.get(join.parent_table);
        return child && parent ? <path key={join.id} d={joinPath(child, parent)} /> : null;
      })}
      {layout.nodes.map(({ table, lane, x, y }) => (
        <rect
          key={table.id}
          x={x}
          y={y}
          width={NODE_WIDTH}
          height={NODE_HEIGHT}
          rx={18}
          data-lane={lane}
        />
      ))}
    </svg>
  );
}
