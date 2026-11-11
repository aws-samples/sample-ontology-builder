import { Database, GitBranch, ListFilter, Search } from 'lucide-react';
import { useId, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { AnswerMapEdge, AnswerMapNode } from './answer-map';
import { mapNeighborhood } from './answer-map';

export type MapSelection = { kind: 'node' | 'edge'; id: string } | null;

export function AnswerMap({
  nodes,
  edges,
  selected,
  onSelect,
  incomplete,
}: {
  nodes: AnswerMapNode[];
  edges: AnswerMapEdge[];
  selected: MapSelection;
  onSelect: (value: MapSelection) => void;
  incomplete: boolean;
}) {
  const { t } = useTranslation('project');
  const marker = useId().replace(/:/g, '');
  const [find, setFind] = useState('');
  const focus = selected?.kind === 'node' ? selected.id : undefined;
  const shown = useMemo(() => mapNeighborhood(nodes, edges, focus), [nodes, edges, focus]);
  const columns = Math.min(3, shown.length);
  const rows = Math.ceil(shown.length / columns);
  const height = Math.max(260, rows * 146 + 48);
  const positions = new Map(
    shown.map((node, index) => [
      node.id,
      {
        x: columns === 1 ? 330 : 110 + (index % columns) * (440 / Math.max(1, columns - 1)),
        y: rows === 1 ? 130 : 85 + Math.floor(index / columns) * 146,
      },
    ]),
  );
  return (
    <section className="answer-map" aria-label={t('explorer.map')}>
      <header className="answer-map-heading">
        <div>
          <GitBranch size={16} />
          <h3>{t('explorer.map')}</h3>
        </div>
        <span>{t('explorer.mapCount', { count: nodes.length })}</span>
      </header>
      {nodes.length > 9 && (
        <label className="answer-map-search">
          <Search size={14} />
          <input
            value={find}
            onChange={(e) => setFind(e.target.value)}
            placeholder={t('explorer.find')}
            aria-label={t('explorer.find')}
          />
          <select
            aria-label={t('explorer.focus')}
            value={focus ?? ''}
            onChange={(e) => onSelect({ kind: 'node', id: e.target.value })}
          >
            <option value="" disabled>
              {t('explorer.focus')}
            </option>
            {nodes
              .filter((n) => `${n.label} ${n.id}`.toLowerCase().includes(find.toLowerCase()))
              .map((n) => (
                <option key={n.id} value={n.id}>
                  {n.label}
                </option>
              ))}
          </select>
        </label>
      )}
      <div className="answer-map-scroll">
        <div className="answer-map-canvas" style={{ height }}>
          <svg viewBox={`0 0 660 ${height}`} preserveAspectRatio="none" aria-hidden="true">
            <defs>
              <marker
                id={marker}
                viewBox="0 0 10 10"
                refX="9"
                refY="5"
                markerWidth="5"
                markerHeight="5"
                orient="auto-start-reverse"
              >
                <path d="M 0 0 L 10 5 L 0 10 z" />
              </marker>
            </defs>
            {edges.map((edge) => {
              const a = positions.get(edge.from),
                b = positions.get(edge.to);
              if (!a || !b) return null;
              const sameRow = a.y === b.y;
              const self = edge.from === edge.to;
              const direction = b.x >= a.x ? 1 : -1;
              const vertical = b.y >= a.y ? 1 : -1;
              const x1 = sameRow ? a.x + 69 * direction : a.x;
              const x2 = sameRow ? b.x - 69 * direction : b.x;
              const y1 = sameRow ? a.y : a.y + 39 * vertical;
              const y2 = sameRow ? b.y : b.y - 39 * vertical;
              const path = self
                ? `M ${a.x + 65} ${a.y - 12} C ${a.x + 140} ${a.y - 105}, ${a.x - 140} ${a.y - 105}, ${a.x - 65} ${a.y - 12}`
                : sameRow
                  ? Math.abs(b.x - a.x) > 250
                    ? `M ${x1} ${y1} C ${x1} ${y1 - 100}, ${x2} ${y2 - 100}, ${x2} ${y2}`
                    : `M ${x1} ${y1} C ${(x1 + x2) / 2} ${y1}, ${(x1 + x2) / 2} ${y2}, ${x2} ${y2}`
                  : `M ${x1} ${y1} C ${x1} ${(y1 + y2) / 2}, ${x2} ${(y1 + y2) / 2}, ${x2} ${y2}`;
              return (
                <path
                  key={edge.id}
                  className="answer-map-line"
                  data-selected={selected?.id === edge.id || undefined}
                  d={path}
                  markerEnd={`url(#${marker})`}
                />
              );
            })}
          </svg>
          {edges.map((edge, index) => {
            const a = positions.get(edge.from),
              b = positions.get(edge.to);
            if (!a || !b) return null;
            return (
              <button
                type="button"
                key={edge.id}
                className="answer-map-edge"
                aria-pressed={selected?.kind === 'edge' && selected.id === edge.id}
                style={{
                  left: `${((a.x + b.x) / 2 / 660) * 100}%`,
                  top:
                    (a.y + b.y) / 2 +
                    (edge.from === edge.to ? -72 : a.y === b.y ? -62 : 0) +
                    (edges.slice(0, index).some((e) => e.from === edge.from && e.to === edge.to)
                      ? 24
                      : 0),
                }}
                title={`${edge.label || t(edge.kind === 'dimension' ? 'explorer.groupBy' : 'explorer.connection')} · ${edge.columns}`}
                onClick={() => onSelect({ kind: 'edge', id: edge.id })}
              >
                {edge.label ||
                  t(edge.kind === 'dimension' ? 'explorer.groupBy' : 'explorer.connection')}
              </button>
            );
          })}
          {shown.map((node) => {
            const position = positions.get(node.id)!;
            const repeated = nodes.some(
              (other) => other.id !== node.id && other.label === node.label,
            );
            const context =
              node.sourceLabel !== node.label && node.sourceLabel !== node.table
                ? node.sourceLabel
                : node.measures.join(' · ') || node.sourceLabel;
            return (
              <button
                type="button"
                className="answer-map-node"
                key={node.id}
                aria-pressed={selected?.kind === 'node' && selected.id === node.id}
                style={{ left: `${(position.x / 660) * 100}%`, top: position.y }}
                onClick={() => onSelect({ kind: 'node', id: node.id })}
              >
                <span className="answer-map-symbol">
                  {node.field ? (
                    <ListFilter size={19} />
                  ) : node.concept ? (
                    <GitBranch size={19} />
                  ) : (
                    <Database size={19} />
                  )}
                </span>
                <strong title={node.label}>{node.label}</strong>
                {repeated && (
                  <span className="answer-map-node-context" title={context}>
                    {context}
                  </span>
                )}
                <small>
                  {node.measures.length
                    ? t('explorer.measure')
                    : node.field
                      ? t('explorer.dimension')
                      : t(node.concept ? 'explorer.concept' : 'explorer.source')}
                </small>
              </button>
            );
          })}
        </div>
      </div>
      <p className="answer-map-hint">{t('explorer.mapHint')}</p>
      {shown.length < nodes.length && (
        <p className="answer-map-note">
          {t('explorer.mapLimited', { shown: shown.length, count: nodes.length })}
        </p>
      )}
      {incomplete && <p className="answer-map-note">{t('basis.joinsIncomplete')}</p>}
    </section>
  );
}
