import { pressable } from '../../components/press';
import { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import { percent } from '../../lib/format';
import {
  TABLE_ROLE,
  tableTitle,
  type JoinKnowledge,
  type MetricKnowledge,
  type TableKnowledge,
  type TermKnowledge,
} from '../../lib/knowledge';
import { growthOrder } from '../../lib/growth-order';
import { LANES, NODE_HEIGHT, NODE_WIDTH, joinPath, layoutMap } from '../../lib/knowledge-map';
import type { Focus } from './knowledge-focus';
import { ArrowMarker, MapCanvas } from './MapCanvas';

/** Every table of the scope in lanes by role, and the measured joins between them. */
export function KnowledgeMap({
  tables,
  joins,
  metrics,
  terms = [],
  focus,
  highlight,
  onFocus,
  onDrill,
  onBackground,
}: {
  tables: TableKnowledge[];
  joins: JoinKnowledge[];
  metrics: MetricKnowledge[];
  terms?: TermKnowledge[];
  focus: Focus | null;
  /** Tables matching a search; the rest are dimmed. Null when not searching. */
  highlight: Set<string> | null;
  onFocus: (focus: Focus) => void;
  /** Open a table's columns; a second click on what is already selected does this. */
  onDrill: (table: string, focus?: Focus) => void;
  onBackground: () => void;
}) {
  const { t } = useTranslation('concepts');
  const layout = useMemo(() => layoutMap(tables, joins), [tables, joins]);
  // The map grows into view as knowledge spreads: from the most joined table out along its
  // joins (lib/growth-order).
  const grown = useMemo(
    () =>
      growthOrder(
        tables.map((t) => t.id),
        joins.map((j) => [j.child_table, j.parent_table]),
      ),
    [tables, joins],
  );
  const bornAt = (id: string) => ({ ['--born' as string]: `${grown.born.get(id) ?? 0}s` });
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

  const selectedTable = focus?.kind === 'table' ? focus.id : null;
  const selectedJoin = focus?.kind === 'join' ? joins.find((j) => j.id === focus.id) : undefined;
  const near = new Set<string>();
  if (selectedTable) {
    near.add(selectedTable);
    for (const join of joins) {
      if (join.child_table === selectedTable) near.add(join.parent_table);
      if (join.parent_table === selectedTable) near.add(join.child_table);
    }
  } else if (selectedJoin) {
    near.add(selectedJoin.child_table).add(selectedJoin.parent_table);
  }
  const lit = (id: string) => (highlight ? highlight.has(id) : !near.size || near.has(id));
  const joinLit = (join: JoinKnowledge) =>
    selectedJoin
      ? join.id === selectedJoin.id
      : selectedTable
        ? join.child_table === selectedTable || join.parent_table === selectedTable
        : !highlight || (highlight.has(join.child_table) && highlight.has(join.parent_table));
  const pickTable = (id: string) =>
    selectedTable === id ? onDrill(id) : onFocus({ kind: 'table', id });

  return (
    <MapCanvas
      bounds={{ x: -24, y: -16, width: layout.width + 48, height: layout.height + 32 }}
      label={t('knowledgeMap.label')}
      defs={<ArrowMarker id="map-arrow" />}
      hint={selectedTable || selectedJoin ? t('knowledgeMap.hintSelected') : t('knowledgeMap.hint')}
      onBackground={onBackground}
    >
      {LANES.map(({ lane, title, caption }) => {
        const x = layout.lanes.find((l) => l.lane === lane)!.x;
        const count = layout.lanes.find((l) => l.lane === lane)!.count;
        return (
          <g key={lane} className="map-lane">
            <rect x={x - 16} y={-8} width={NODE_WIDTH + 32} height={layout.height + 16} rx={20} />
            <text x={x} y={18} className="map-lane-title">
              {title} <tspan className="map-lane-count">{count}</tspan>
            </text>
            <text x={x} y={38} className="map-lane-caption">
              {caption}
            </text>
          </g>
        );
      })}
      {joins.map((join, index) => {
        const child = at.get(join.child_table);
        const parent = at.get(join.parent_table);
        if (!child || !parent) return null;
        const on = joinLit(join);
        const label = `${join.cardinality} · ${join.coverage === null ? t('knowledgeMap.linked') : percent(join.coverage)}`;
        return (
          <g
            key={join.id}
            data-selectable
            data-from={grown.from[index]}
            style={bornAt(grown.from[index] === 'a' ? join.parent_table : join.child_table)}
            className={`map-join${on ? ' lit' : ''}${join.inner_safe ? '' : ' partial'}${selectedJoin?.id === join.id ? ' selected' : ''}`}
            {...pressable(
              () =>
                selectedJoin?.id === join.id
                  ? onDrill(join.child_table, { kind: 'join', id: join.id })
                  : onFocus({ kind: 'join', id: join.id }),
              `${join.child_table} → ${join.parent_table} · ${label}`,
            )}
          >
            <path d={joinPath(child, parent)} className="map-join-hit" />
            <path
              d={joinPath(child, parent)}
              className="map-join-line"
              markerEnd="url(#map-arrow)"
              // Drawn in along its length; a partial join keeps its dashes.
              pathLength={join.inner_safe ? 1 : undefined}
            >
              <title>{`${tableTitle(child.table)} → ${tableTitle(parent.table)} (${label})`}</title>
            </path>
            {(selectedTable || selectedJoin) && on && (
              // What the selected table knows travelling along its joins.
              <path
                d={joinPath(child, parent)}
                className="graph-edge-flow"
                pathLength={1}
                data-toward={join.parent_table === selectedTable ? 'in' : 'out'}
                aria-hidden="true"
              />
            )}
          </g>
        );
      })}
      {layout.nodes.map(({ table, x, y }) => {
        const selected = selectedTable === table.id;
        const count = metricCount.get(table.id) ?? 0;
        return (
          <g
            key={table.id}
            data-selectable
            data-role={table.role}
            style={bornAt(table.id)}
            className={`map-node${lit(table.id) ? ' lit' : ''}${selected ? ' selected' : ''}`}
            transform={`translate(${x} ${y})`}
            role="button"
            tabIndex={0}
            aria-pressed={selected}
            aria-label={`${tableTitle(table)} · ${TABLE_ROLE[table.role]}`}
            onClick={() => pickTable(table.id)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' || event.key === ' ') {
                event.preventDefault();
                pickTable(table.id);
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
    </MapCanvas>
  );
}

function clip(text: string, length: number): string {
  return text.length > length ? `${text.slice(0, length - 1)}…` : text;
}
