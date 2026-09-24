import { Maximize, Minus, Plus } from 'lucide-react';
import { useMemo, useRef, useState } from 'react';
import { percent } from '../../lib/format';
import {
  TABLE_ROLE,
  tableTitle,
  type JoinKnowledge,
  type MetricKnowledge,
  type TableKnowledge,
  type TermKnowledge,
} from '../../lib/knowledge';
import { LANES, NODE_HEIGHT, NODE_WIDTH, joinPath, layoutMap } from '../../lib/knowledge-map';

export type Selection = { kind: 'table' | 'join'; id: string } | null;

const PAD = 40;

export function KnowledgeMap({
  tables,
  joins,
  metrics,
  terms = [],
  selection,
  highlight,
  onSelect,
}: {
  tables: TableKnowledge[];
  joins: JoinKnowledge[];
  metrics: MetricKnowledge[];
  terms?: TermKnowledge[];
  selection: Selection;
  /** Tables matching a search; the rest are dimmed. Null when not searching. */
  highlight: Set<string> | null;
  onSelect: (selection: Selection) => void;
}) {
  const layout = useMemo(() => layoutMap(tables, joins), [tables, joins]);
  const [camera, setCamera] = useState({ x: 0, y: 0, zoom: 1 });
  const svg = useRef<SVGSVGElement>(null);
  const drag = useRef<{ x: number; y: number; cx: number; cy: number; moved: boolean } | null>(
    null,
  );
  const at = new Map(layout.nodes.map((node) => [node.table.id, node]));
  const termsOf = new Map<string, string[]>();
  for (const term of terms) {
    for (const ref of term.refers) {
      if (ref.table) termsOf.set(ref.table, [...(termsOf.get(ref.table) ?? []), term.term]);
    }
  }
  const metricCount = new Map<string, number>();
  for (const metric of metrics) {
    if (metric.status === 'valid')
      metricCount.set(metric.table, (metricCount.get(metric.table) ?? 0) + 1);
  }

  const selectedJoin =
    selection?.kind === 'join' ? joins.find((j) => j.id === selection.id) : undefined;
  const focus = new Set<string>();
  if (selection?.kind === 'table') {
    focus.add(selection.id);
    for (const join of joins) {
      if (join.child_table === selection.id) focus.add(join.parent_table);
      if (join.parent_table === selection.id) focus.add(join.child_table);
    }
  } else if (selectedJoin) {
    focus.add(selectedJoin.child_table).add(selectedJoin.parent_table);
  }
  const lit = (id: string) => (highlight ? highlight.has(id) : !focus.size || focus.has(id));
  const joinLit = (join: JoinKnowledge) =>
    selectedJoin
      ? join.id === selectedJoin.id
      : selection?.kind === 'table'
        ? join.child_table === selection.id || join.parent_table === selection.id
        : !highlight || (highlight.has(join.child_table) && highlight.has(join.parent_table));

  const width = layout.width + PAD * 2;
  const height = layout.height + PAD * 2;
  const zoom = (factor: number) =>
    setCamera((c) => ({ ...c, zoom: Math.min(2.5, Math.max(0.4, c.zoom * factor)) }));
  const scale = () => {
    const box = svg.current?.getBoundingClientRect();
    return box ? Math.max(width / box.width, height / box.height) : 1;
  };

  return (
    <div className="knowledge-map">
      <div className="map-controls">
        <button type="button" aria-label="확대" onClick={() => zoom(1.2)}>
          <Plus size={16} aria-hidden="true" />
        </button>
        <button type="button" aria-label="축소" onClick={() => zoom(1 / 1.2)}>
          <Minus size={16} aria-hidden="true" />
        </button>
        <button
          type="button"
          aria-label="전체 보기"
          onClick={() => setCamera({ x: 0, y: 0, zoom: 1 })}
        >
          <Maximize size={16} aria-hidden="true" />
        </button>
      </div>
      <svg
        ref={svg}
        viewBox={`${-PAD} ${-PAD} ${width} ${height}`}
        role="group"
        aria-label="지식 지도: 테이블과 측정된 조인"
        onWheel={(event) => {
          if (!event.ctrlKey && !event.metaKey) return;
          event.preventDefault();
          zoom(event.deltaY < 0 ? 1.1 : 1 / 1.1);
        }}
        onPointerDown={(event) => {
          if (event.button !== 0 || (event.target as Element).closest('[data-selectable]')) return;
          drag.current = {
            x: event.clientX,
            y: event.clientY,
            cx: camera.x,
            cy: camera.y,
            moved: false,
          };
          event.currentTarget.setPointerCapture(event.pointerId);
        }}
        onPointerMove={(event) => {
          const active = drag.current;
          if (!active) return;
          const dx = event.clientX - active.x;
          const dy = event.clientY - active.y;
          if (Math.hypot(dx, dy) > 3) active.moved = true;
          const s = scale();
          setCamera((c) => ({ ...c, x: active.cx + dx * s, y: active.cy + dy * s }));
        }}
        onPointerUp={() => {
          if (drag.current && !drag.current.moved) onSelect(null);
          drag.current = null;
        }}
      >
        <defs>
          <marker
            id="map-arrow"
            viewBox="0 0 10 10"
            refX="9"
            refY="5"
            markerWidth="7"
            markerHeight="7"
            orient="auto-start-reverse"
          >
            <path d="M 0 1 L 9 5 L 0 9 z" className="map-arrow" />
          </marker>
        </defs>
        <g transform={`translate(${camera.x} ${camera.y}) scale(${camera.zoom})`}>
          {LANES.map(({ lane, title, caption }) => {
            const x = layout.lanes.find((l) => l.lane === lane)!.x;
            const count = layout.lanes.find((l) => l.lane === lane)!.count;
            return (
              <g key={lane} className="map-lane">
                <rect
                  x={x - 16}
                  y={-8}
                  width={NODE_WIDTH + 32}
                  height={layout.height + 16}
                  rx={20}
                />
                <text x={x} y={18} className="map-lane-title">
                  {title} <tspan className="map-lane-count">{count}</tspan>
                </text>
                <text x={x} y={38} className="map-lane-caption">
                  {caption}
                </text>
              </g>
            );
          })}
          {joins.map((join) => {
            const child = at.get(join.child_table);
            const parent = at.get(join.parent_table);
            if (!child || !parent) return null;
            const on = joinLit(join);
            const label = `${join.cardinality} · ${join.coverage === null ? '연결' : percent(join.coverage)}`;
            return (
              <g
                key={join.id}
                data-selectable
                className={`map-join${on ? ' lit' : ''}${join.inner_safe ? '' : ' partial'}${selectedJoin?.id === join.id ? ' selected' : ''}`}
                onClick={() => onSelect({ kind: 'join', id: join.id })}
              >
                <path d={joinPath(child, parent)} className="map-join-hit" />
                <path
                  d={joinPath(child, parent)}
                  className="map-join-line"
                  markerEnd="url(#map-arrow)"
                >
                  <title>{`${tableTitle(child.table)} → ${tableTitle(parent.table)} (${label})`}</title>
                </path>
              </g>
            );
          })}
          {layout.nodes.map(({ table, x, y }) => {
            const selected = selection?.kind === 'table' && selection.id === table.id;
            const count = metricCount.get(table.id) ?? 0;
            return (
              <g
                key={table.id}
                data-selectable
                data-role={table.role}
                className={`map-node${lit(table.id) ? ' lit' : ''}${selected ? ' selected' : ''}`}
                transform={`translate(${x} ${y})`}
                role="button"
                tabIndex={0}
                aria-pressed={selected}
                aria-label={`${tableTitle(table)} · ${TABLE_ROLE[table.role]}`}
                onClick={() => onSelect({ kind: 'table', id: table.id })}
                onKeyDown={(event) => {
                  if (event.key === 'Enter' || event.key === ' ') {
                    event.preventDefault();
                    onSelect({ kind: 'table', id: table.id });
                  }
                }}
              >
                <rect width={NODE_WIDTH} height={NODE_HEIGHT} rx={14} className="map-node-card" />
                <rect
                  width={4}
                  height={NODE_HEIGHT - 22}
                  x={0}
                  y={11}
                  rx={2}
                  className="map-node-role"
                />
                <text x={16} y={25} className="map-node-title">
                  {clip(tableTitle(table), 16)}
                </text>
                <text x={16} y={43} className="map-node-name">
                  {clip(table.name, 26)}
                </text>
                {(termsOf.get(table.id) ?? []).length > 0 && (
                  <g transform={`translate(${NODE_WIDTH - 12} ${NODE_HEIGHT - 12})`}>
                    <text textAnchor="end" className="map-node-term">
                      {clip(`#${[...new Set(termsOf.get(table.id))].join(' #')}`, 18)}
                    </text>
                  </g>
                )}
                {count > 0 && (
                  <g transform={`translate(${NODE_WIDTH - 14} 20)`} className="map-node-badge">
                    <text textAnchor="end">ƒ {count}</text>
                  </g>
                )}
              </g>
            );
          })}
        </g>
      </svg>
      <p className="map-hint">
        카드를 누르면 연결된 것만 밝아집니다. 선을 누르면 조인 근거를 봅니다. 빈 곳을 끌어 옮기고,
        ⌘/Ctrl + 스크롤로 확대합니다.
      </p>
    </div>
  );
}

function clip(text: string, length: number): string {
  return text.length > length ? `${text.slice(0, length - 1)}…` : text;
}
