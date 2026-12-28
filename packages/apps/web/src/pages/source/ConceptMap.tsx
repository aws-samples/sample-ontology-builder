import { pressable } from '../../components/press';
import { useMemo } from 'react';
import { BookOpen } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import {
  type ConceptGraph,
  type DocumentSource,
  type GraphEdge,
  type GraphNode,
} from '../../lib/concept-graph';
import { tableTitle, type TableKnowledge, shownLabel } from '../../lib/knowledge';
import { laneOf } from '../../lib/knowledge-map';
import { useGraphLayout } from '../../lib/use-graph-layout';
import { growthOrder } from '../../lib/growth-order';
import { grownKey, useGrownOnce } from '../../lib/grown-once';
import { fit, press } from './FocusMap';
import type { Drill, Focus } from './knowledge-focus';
import { ArrowMarker, MapCanvas } from './MapCanvas';
import { LoaderMark } from '../../components/LoaderMark';

/** A point `by` along the way from `a` to `b`: a line ends on a circle's edge, not its middle. */
function toward(a: GraphNode, b: GraphNode, by: number) {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const length = Math.hypot(dx, dy) || 1;
  return { x: a.x + (dx / length) * by, y: a.y + (dy / length) * by };
}

/** An arc of a circle of radius r, from angle a to b (radians, clockwise from the top). */
function arc(r: number, a: number, b: number): string {
  const at = (t: number) => `${(r * Math.sin(t)).toFixed(2)} ${(-r * Math.cos(t)).toFixed(2)}`;
  return `M ${at(a)} A ${r} ${r} 0 ${b - a > Math.PI ? 1 : 0} 1 ${at(b)}`;
}

/**
 * What a concept is made of, around it: one arc for each table that records it, in that
 * table's kind (event, reference, snapshot), with a gap between. Drawn in, one after
 * another, as the concept arrives.
 */
function TableRing({ r, lanes }: { r: number; lanes: string[] }) {
  if (!lanes.length) return null;
  const gap = lanes.length > 1 ? Math.min(0.18, (Math.PI * 2) / lanes.length / 4) : 0;
  const share = (Math.PI * 2) / lanes.length;
  return (
    <g className="graph-ring" aria-hidden="true">
      {lanes.map((lane, i) =>
        lanes.length === 1 ? (
          <circle key={i} r={r} data-lane={lane} style={{ ['--i' as string]: i }} />
        ) : (
          <path
            key={i}
            d={arc(r, i * share + gap / 2, (i + 1) * share - gap / 2)}
            data-lane={lane}
            pathLength={1}
            style={{ ['--i' as string]: i }}
          />
        ),
      )}
    </g>
  );
}

/** A relation that also runs the other way bends aside, so both stay visible. */
function edgePath(edge: GraphEdge, bend: boolean): string {
  const { source, target } = edge;
  const start = toward(source, target, source.r + 2);
  const end = toward(target, source, target.r + 6);
  if (!bend) return `M ${start.x} ${start.y} L ${end.x} ${end.y}`;
  const mx = (start.x + end.x) / 2;
  const my = (start.y + end.y) / 2;
  const dx = end.x - start.x;
  const dy = end.y - start.y;
  const length = Math.hypot(dx, dy) || 1;
  const off = Math.min(40, length * 0.18);
  return `M ${start.x} ${start.y} Q ${mx - (dy / length) * off} ${my + (dx / length) * off}, ${end.x} ${end.y}`;
}

const NO_DOCUMENTS: DocumentSource[] = [];

/**
 * The knowledge as concepts: 유저, 결제, 상품 … sized by how many tables hold them, joined
 * by what refers to what; the tables that record each hang off it, and so do learned words.
 */
export function ConceptMap({
  graph,
  tables,
  documents = NO_DOCUMENTS,
  focus,
  highlight,
  recent,
  onFocus,
  onDrill,
  onOpenDocument,
  onBackground,
}: {
  graph: ConceptGraph;
  tables: TableKnowledge[];
  /** Documents, each hung off the concepts it speaks of. */
  documents?: DocumentSource[];
  onOpenDocument?: (id: string) => void;
  focus: Focus | null;
  /** Node ids (`c:…`, `t:…`) matching a search; the rest are dimmed. */
  highlight: Set<string> | null;
  /** Node ids new lately: ringed, apart from what is lit. */
  recent?: Map<string, 'added' | 'changed'>;
  onFocus: (focus: Focus) => void;
  onDrill: (drill: Drill) => void;
  onBackground: () => void;
}) {
  const { t } = useTranslation('concepts');
  // Laid out in a worker (lib/use-graph-layout): until it has come, the map says so.
  const layout = useGraphLayout(graph, tables, documents);
  // The graph grows into view as knowledge spreads: from its most connected concept out
  // along what joins it, what is new lately arriving last (lib/growth-order).
  const grown = useMemo(
    () =>
      growthOrder(
        layout?.nodes.map((n) => n.id) ?? [],
        layout?.edges.map((e) => [e.source.id, e.target.id]) ?? [],
        new Set(recent?.keys() ?? []),
      ),
    [layout, recent],
  );
  // Grown once already in this tab: every arrival is already over, nothing replays.
  const grownBefore = useGrownOnce(grownKey(layout?.nodes.map((n) => n.id) ?? []));
  if (!layout) {
    return (
      <div className="graph-layout-loading" role="status">
        <LoaderMark />
        <span>{t('conceptMap.laying')}</span>
      </div>
    );
  }
  const bornAt = (id: string) => ({
    ['--born' as string]: grownBefore ? '-60s' : `${grown.born.get(id) ?? 0}s`,
  });
  const byDocument = new Map(documents.map((d) => [d.id, d]));
  const byTable = new Map(tables.map((t) => [t.id, t]));
  const info = new Map(graph.concepts.map((c) => [c.concept.name, c]));
  const reverse = new Set(
    layout.edges.filter((e) => e.kind === 'relation').map((e) => `${e.source.id}>${e.target.id}`),
  );

  const selected =
    focus?.kind === 'concept'
      ? `c:${focus.id}`
      : focus?.kind === 'table'
        ? `t:${focus.id}`
        : focus?.kind === 'document'
          ? `d:${focus.id}`
          : null;
  const near = new Set<string>();
  if (selected) {
    near.add(selected);
    for (const edge of layout.edges) {
      if (edge.source.id === selected) near.add(edge.target.id);
      if (edge.target.id === selected) near.add(edge.source.id);
    }
  }
  const lit = (id: string) => (highlight ? highlight.has(id) : !selected || near.has(id));
  const edgeLit = (edge: GraphEdge) =>
    selected
      ? edge.source.id === selected || edge.target.id === selected
      : !highlight || (highlight.has(edge.source.id) && highlight.has(edge.target.id));
  const pick = (node: GraphNode) => {
    if (node.kind === 'term') return onFocus({ kind: 'list', list: 'concepts' });
    if (node.kind === 'document') {
      if (selected === node.id) onOpenDocument?.(node.ref);
      else onFocus({ kind: 'document', id: node.ref });
      return;
    }
    const kind = node.kind === 'concept' ? 'concept' : 'table';
    if (node.kind === 'concept' && !info.get(node.ref)?.tables.length)
      return onFocus({ kind: 'concept', id: node.ref });
    if (selected === node.id) onDrill({ kind, id: node.ref });
    else onFocus({ kind, id: node.ref });
  };

  return (
    <MapCanvas
      bounds={layout.bounds}
      label={t('conceptMap.label')}
      whole
      defs={
        <>
          <ArrowMarker id="concept-arrow" />
          <ArrowMarker id="concept-kind" hollow />
        </>
      }
      hint={
        !tables.length
          ? t('conceptMap.documentHint')
          : selected
            ? t('conceptMap.hintSelected')
            : t('conceptMap.hint')
      }
      onBackground={onBackground}
    >
      {layout.edges.map((edge, index) => (
        <g
          key={edge.id}
          style={bornAt(grown.from[index] === 'a' ? edge.target.id : edge.source.id)}
          data-from={grown.from[index]}
          className={`graph-edge ${edge.kind}${edgeLit(edge) ? ' lit' : ''}${
            edge.link && !edge.link.measured ? ' stated' : ''
          }`}
          data-selectable={edge.kind === 'relation' || undefined}
          {...(edge.kind === 'relation'
            ? pressable(
                () => onFocus({ kind: 'concept', id: edge.source.ref, tab: 'overview' }),
                `${edge.source.ref} → ${edge.target.ref}`,
              )
            : {})}
        >
          <path
            d={edgePath(
              edge,
              edge.kind === 'relation' && reverse.has(`${edge.target.id}>${edge.source.id}`),
            )}
            markerEnd={
              edge.kind === 'relation'
                ? 'url(#concept-arrow)'
                : edge.kind === 'broader'
                  ? 'url(#concept-kind)'
                  : undefined
            }
            // Drawn in along its length: only a solid relation (a dashed line keeps its dashes).
            pathLength={edge.kind === 'relation' && edge.link?.measured !== false ? 1 : undefined}
            style={
              edge.kind === 'relation'
                ? { strokeWidth: Math.min(4, 1.2 + (edge.link?.relations.length ?? 1) * 0.5) }
                : undefined
            }
          >
            {edge.kind === 'broader' && (
              <title>
                {t('graphLegend.kindOf', {
                  narrower: shownLabel(info.get(edge.source.ref)?.concept ?? {}, edge.source.ref),
                  broader: shownLabel(info.get(edge.target.ref)?.concept ?? {}, edge.target.ref),
                })}
              </title>
            )}
            {edge.link && (
              <title>
                {[
                  `${shownLabel(info.get(edge.link.from)?.concept ?? {})} → ${shownLabel(info.get(edge.link.to)?.concept ?? {})}`,
                  ...edge.link.relations.map(
                    (r) =>
                      `· ${shownLabel(r, r.columns.join(', '))} (${byTable.get(r.table)?.name ?? r.table}, ${
                        r.join ? t('concept.measured') : t('concept.judged')
                      })`,
                  ),
                ].join('\n')}
              </title>
            )}
          </path>
          {selected && edgeLit(edge) && (
            // What the selected node knows travelling along what joins it.
            <path
              className="graph-edge-flow"
              d={edgePath(
                edge,
                edge.kind === 'relation' && reverse.has(`${edge.target.id}>${edge.source.id}`),
              )}
              pathLength={1}
              data-toward={edge.source.id === selected ? 'out' : 'in'}
              aria-hidden="true"
            />
          )}
        </g>
      ))}
      {layout.nodes.map((node) => {
        const on = lit(node.id);
        const common = {
          style: bornAt(node.id),
          'data-selectable': true,
          role: 'button',
          tabIndex: 0,
          'aria-pressed': selected === node.id,
          'data-recent': recent?.get(node.id),
          onClick: () => pick(node),
          onKeyDown: press(() => pick(node)),
        };
        if (node.kind === 'concept') {
          const c = info.get(node.ref)!;
          return (
            <g
              key={node.id}
              {...common}
              aria-label={
                c.projectNode
                  ? `${c.projectNode.label} · ${t(`projectGraph.kinds.${c.projectNode.kind}`, { defaultValue: c.projectNode.kind })}`
                  : t('conceptMap.concept', { label: shownLabel(c.concept, c.concept.name) })
              }
              className={`graph-concept${on ? ' lit' : ''}${selected === node.id ? ' selected' : ''}${
                c.isolated ? ' isolated' : ''
              }`}
              transform={`translate(${node.x} ${node.y})`}
            >
              <circle r={node.r} className="graph-concept-body" />
              <TableRing
                r={node.r + 5}
                lanes={c.tables.map((id) => {
                  const table = byTable.get(id);
                  return table ? laneOf(table) : 'snapshot';
                })}
              />
              {c.tables.length ? (
                <text y={5} textAnchor="middle" className="graph-concept-count">
                  {c.tables.length}
                </text>
              ) : (
                <BookOpen x={-7} y={-7} width={14} height={14} aria-hidden="true" />
              )}
              {/* Under the ring and clear of it. A word people defined is a node of its own
                  beside the concept, so only the metrics are counted here. */}
              <g transform={`translate(0 ${node.r + 10})`}>
                <g className="graph-concept-words">
                  <text y={12} textAnchor="middle" className="graph-concept-label">
                    {shownLabel(c.concept, c.concept.name)}
                  </text>
                  {c.metrics.length > 0 && (
                    <text y={27} textAnchor="middle" className="graph-concept-meta">
                      {t('conceptMap.metrics', { count: c.metrics.length })}
                    </text>
                  )}
                </g>
              </g>
            </g>
          );
        }
        if (node.kind === 'table') {
          const table = byTable.get(node.ref)!;
          const home = layout.nodes.find((n) => n.id === `c:${graph.home.get(table.id)}`);
          const right = !home || node.x >= home.x;
          return (
            <g
              key={node.id}
              {...common}
              aria-label={t('conceptMap.table', { title: tableTitle(table) })}
              data-lane={laneOf(table)}
              className={`graph-table${on ? ' lit' : ''}${selected === node.id ? ' selected' : ''}${
                (selected && near.has(node.id)) || highlight?.has(node.id) ? ' named' : ''
              }`}
              transform={`translate(${node.x} ${node.y})`}
            >
              <rect x={-6} y={-6} width={12} height={12} rx={3} />
              <text
                x={right ? 12 : -12}
                y={4}
                textAnchor={right ? 'start' : 'end'}
                className="graph-table-label"
              >
                {fit(tableTitle(table), 130, 11)}
              </text>
              <title>{`${tableTitle(table)} · ${table.id}`}</title>
            </g>
          );
        }
        if (node.kind === 'document') {
          const doc = byDocument.get(node.ref)!;
          return (
            <g
              key={node.id}
              {...common}
              aria-label={t('conceptMap.document', { name: doc.name })}
              className={`graph-document${on ? ' lit' : ''}${selected === node.id ? ' selected' : ''}${
                (selected && near.has(node.id)) || highlight?.has(node.id) ? ' named' : ''
              }`}
              transform={`translate(${node.x} ${node.y})`}
            >
              <path d="M -6 -8 H 3 L 7 -4 V 8 H -6 Z" />
              <path d="M 3 -8 V -4 H 7" className="graph-document-fold" />
              <text x={12} y={4} className="graph-table-label">
                {fit(doc.name, 130, 11)}
              </text>
              <title>{t('conceptMap.documentTitle', { name: doc.name })}</title>
            </g>
          );
        }
        return (
          <g
            key={node.id}
            {...common}
            aria-label={t('conceptMap.term', { term: node.ref })}
            className={`graph-term${on ? ' lit' : ''}`}
            transform={`translate(${node.x} ${node.y})`}
          >
            <text y={4} textAnchor="middle">
              #{node.ref}
            </text>
          </g>
        );
      })}
    </MapCanvas>
  );
}
