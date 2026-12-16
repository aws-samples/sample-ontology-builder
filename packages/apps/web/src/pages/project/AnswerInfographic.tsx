import { Database, GitBranch, Link2, Table2 } from 'lucide-react';
import { useId, type CSSProperties } from 'react';
import { useTranslation } from 'react-i18next';
import type { boardValues, BoardValue } from './answer-board';
import type { AnswerMapEdge, AnswerMapNode } from './answer-map';
import type { MapSelection } from './AnswerMap';
import './answer-infographic.css';

// Each branch keeps its color and row identity, independent of magnitude.
const COLORS = [1, 2, 3].map((i) => `var(--infographic-${i}-rgb)`);

/** The recorded sources, grouping, and returned values form one visual explanation. */
export function AnswerInfographic({
  data,
  nodes,
  edges,
  selected,
  selectedRow,
  selectedValue,
  onSelect,
  onSelectValue,
  onOpenData,
}: {
  data: ReturnType<typeof boardValues>;
  nodes: AnswerMapNode[];
  edges: AnswerMapEdge[];
  selected: MapSelection;
  selectedRow: number | null;
  selectedValue: string | null;
  onSelect: (selection: MapSelection) => void;
  onSelectValue: (value: BoardValue) => void;
  onOpenData: () => void;
}) {
  const { t } = useTranslation('project');
  const id = useId().replace(/:/g, '');
  const sources = nodes.filter((node) => !node.field);
  const dimensions = nodes.filter((node) => node.field);
  const dimension = dimensions.length === 1 ? dimensions[0] : undefined;
  const groupSource = sources.find((node) => node.table === dimension?.table);
  const joined =
    sources.length === 2 &&
    edges.some(
      (edge) =>
        edge.kind === 'join' &&
        sources.some((node) => node.id === edge.from) &&
        sources.some((node) => node.id === edge.to) &&
        edge.from !== edge.to,
    );
  const groupContent = (
    <>
      <GitBranch size={16} aria-hidden="true" />
      <span>
        <small>{groupSource?.label || dimension?.sourceLabel || t('explorer.dimension')}</small>
        <strong>{data.groupLabel}</strong>
      </span>
    </>
  );

  return (
    <section className="answer-board answer-infographic" aria-label={t('explorer.board.title')}>
      <header className="infographic-heading">
        <div>
          <span>{t('explorer.board.visualReading')}</span>
          <h3>{data.metricLabel}</h3>
        </div>
        <button type="button" onClick={onOpenData}>
          <Table2 size={13} aria-hidden="true" />
          {t('explorer.board.table')}
        </button>
      </header>

      <div className="infographic-story">
        {sources.length > 0 && (
          <div className="infographic-sources">
            <span className="infographic-caption">{t('explorer.board.readSources')}</span>
            <div>
              {sources.map((node, index) => (
                <div className="infographic-source-pair" key={node.id}>
                  {index > 0 && joined && <Link2 size={14} aria-hidden="true" />}
                  <button
                    type="button"
                    className="infographic-source"
                    aria-label={`${node.label} · ${node.sourceLabel}`}
                    aria-pressed={selected?.kind === 'node' && selected.id === node.id}
                    onClick={() => onSelect({ kind: 'node', id: node.id })}
                  >
                    <Database size={16} aria-hidden="true" />
                    <span>{node.label}</span>
                  </button>
                </div>
              ))}
            </div>
          </div>
        )}
        <div className="infographic-grouping" data-connected={sources.length > 0 || undefined}>
          <span className="infographic-caption">{t('explorer.board.splitBy')}</span>
          {dimension ? (
            <button
              type="button"
              className="infographic-group"
              aria-label={`${dimension.sourceLabel} · ${dimension.label}`}
              aria-pressed={selected?.kind === 'node' && selected.id === dimension.id}
              onClick={() => onSelect({ kind: 'node', id: dimension.id })}
            >
              {groupContent}
            </button>
          ) : (
            <div className="infographic-group">{groupContent}</div>
          )}
        </div>

        <svg
          className="infographic-branches"
          viewBox="0 0 480 62"
          preserveAspectRatio="none"
          aria-hidden="true"
        >
          {data.values.map((value, index) => {
            const x = ((index + 0.5) / data.values.length) * 480;
            return (
              <path
                key={value.id}
                d={`M240 0 V12 C240 40 ${x} 24 ${x} 62`}
                fill="none"
                stroke={`rgb(${COLORS[index]})`}
                strokeWidth="1.4"
              />
            );
          })}
        </svg>
        <ul
          className="infographic-results"
          style={{ '--result-count': data.values.length } as CSSProperties}
        >
          {data.values.map((value, index) => {
            // Area, not diameter, represents the value. Zero stays zero.
            const radius = 64 * Math.sqrt(value.number! / data.max);
            const color = COLORS[index];
            const gradient = `${id}-result-${index}`;
            const active =
              selectedValue === value.id || (!selectedValue && selectedRow === value.row);
            return (
              <li key={value.id} style={{ '--result-rgb': color } as CSSProperties}>
                <button
                  type="button"
                  className="infographic-result"
                  aria-label={t('explorer.board.selectValue', {
                    label: value.label,
                    value: value.exact,
                  })}
                  aria-pressed={active}
                  onClick={() => onSelectValue(value)}
                >
                  <span className="infographic-orb">
                    <svg viewBox="0 0 160 160" aria-hidden="true">
                      <defs>
                        <radialGradient id={gradient} cx="35%" cy="25%" r="85%">
                          <stop stopColor={`rgb(${color})`} stopOpacity=".3" />
                          <stop offset="1" stopColor={`rgb(${color})`} stopOpacity=".06" />
                        </radialGradient>
                      </defs>
                      <path
                        d={`M80 0 V${80 - radius}`}
                        stroke={`rgb(${color})`}
                        strokeOpacity=".65"
                        fill="none"
                      />
                      <circle
                        className="infographic-value-area"
                        cx="80"
                        cy="80"
                        r={radius}
                        fill={`url(#${gradient})`}
                        stroke={`rgb(${color})`}
                        strokeWidth="1"
                      />
                      <circle
                        className="infographic-selection-ring"
                        cx="80"
                        cy="80"
                        r="73"
                        fill="none"
                        stroke={`rgb(${color})`}
                        strokeDasharray="2 5"
                      />
                    </svg>
                    <strong
                      title={value.exact}
                      style={{ '--value-length': Math.max(1, value.value.length) } as CSSProperties}
                    >
                      {value.value}
                    </strong>
                  </span>
                  <span className="infographic-result-label">
                    <i aria-hidden="true" />
                    <span>
                      {data.groupLabel} {value.label}
                    </span>
                  </span>
                  {value.value !== value.exact && (
                    <small className="infographic-exact">{value.exact}</small>
                  )}
                </button>
              </li>
            );
          })}
        </ul>
      </div>
      <footer className="infographic-footer">
        <span>{t('explorer.board.areaScale')}</span>
        <span>{t('explorer.board.inspectBranch')}</span>
      </footer>
    </section>
  );
}
