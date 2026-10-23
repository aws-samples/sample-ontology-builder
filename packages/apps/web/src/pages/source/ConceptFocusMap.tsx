import { shown, shownLabel } from '../../lib/knowledge';
import { ArrowLeft, ChevronRight } from 'lucide-react';
import { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import { layoutConceptFocus, type ConceptInfo } from '../../lib/concept-graph';
import type { TableKnowledge } from '../../lib/knowledge';
import { Card, Row } from './FocusMap';
import type { Drill, Focus } from './knowledge-focus';
import { MapCanvas } from './MapCanvas';

/**
 * One concept drilled into: every table that holds it, each with the columns that
 * identify one — "유저" is `guid` here, `account_key` there. A table opens its columns.
 */
export function ConceptFocusMap({
  info,
  tables,
  focus,
  onFocus,
  onDrill,
  onOverview,
  onBackground,
}: {
  info: ConceptInfo;
  tables: TableKnowledge[];
  focus: Focus | null;
  onFocus: (focus: Focus) => void;
  onDrill: (drill: Drill) => void;
  onOverview: () => void;
  onBackground: () => void;
}) {
  const { t } = useTranslation('concepts');
  const layout = useMemo(() => layoutConceptFocus(info, tables), [info, tables]);
  const { centre } = layout;
  const chosen =
    focus?.kind === 'table' && focus.tab === 'columns' && focus.item
      ? `${focus.id}.${focus.item}`
      : null;
  const records = new Set(info.records);
  return (
    <MapCanvas
      bounds={{ x: -20, y: -20, width: layout.width + 40, height: layout.height + 40 }}
      label={t('conceptFocus.label', { concept: shownLabel(info.concept, info.concept.name) })}
      hint={t('conceptFocus.hint', {
        concept: shownLabel(info.concept, info.concept.name),
        tables: info.tables.length,
        columns: info.identifiers.length,
      })}
      overlay={
        <nav className="map-crumbs" aria-label={t('focus.crumbs')}>
          <button type="button" onClick={onOverview}>
            <ArrowLeft size={14} aria-hidden="true" />
            {t('view.graph')}
          </button>
          <ChevronRight size={13} aria-hidden="true" />
          <strong>{shownLabel(info.concept, info.concept.name)}</strong>
        </nav>
      }
      onBackground={onBackground}
    >
      {layout.links.map((link) => (
        <g
          key={`${link.table}.${link.column}`}
          className={`map-join${!chosen || chosen === `${link.table}.${link.column}` ? ' lit' : ''}`}
        >
          <path d={link.path} className="map-join-line" />
        </g>
      ))}
      <g className="graph-concept lit selected" transform={`translate(${centre.x} ${centre.y})`}>
        <circle r={centre.r} className="graph-concept-body" />
        <text y={-2} textAnchor="middle" className="focus-concept-label">
          {shownLabel(info.concept, info.concept.name)}
        </text>
        <text y={16} textAnchor="middle" className="graph-concept-meta">
          {info.concept.name}
        </text>
      </g>
      {layout.cards.map((card) => (
        <Card
          key={card.table.id}
          card={card}
          onOpen={() => onDrill({ kind: 'table', id: card.table.id })}
        >
          {card.rows.map((row) => {
            const c = card.table.columns.find((col) => col.name === row.column);
            const key = card.table.key_columns.includes(row.column);
            return (
              <Row
                key={row.key}
                card={card}
                row={row}
                label={shownLabel(c ?? {}, row.column)}
                name={row.column}
                tag={
                  key && records.has(card.table.id)
                    ? t('focus.tagRecord')
                    : key
                      ? t('focus.tagKey')
                      : ''
                }
                tagKind="key"
                selected={chosen === `${card.table.id}.${row.column}`}
                dim={Boolean(chosen) && chosen !== `${card.table.id}.${row.column}`}
                match={false}
                title={[shown(c ?? {}).label, row.column, shown(c ?? {}).description]
                  .filter(Boolean)
                  .join(' · ')}
                onPick={() =>
                  onFocus({ kind: 'table', id: card.table.id, tab: 'columns', item: row.column })
                }
              />
            );
          })}
        </Card>
      ))}
    </MapCanvas>
  );
}
