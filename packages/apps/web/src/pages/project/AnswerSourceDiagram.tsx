import {
  ArrowDown,
  ArrowRight,
  Database,
  GitBranch,
  KeyRound,
  ListFilter,
  Sigma,
} from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { Answer } from '../../lib/questions';
import type { AnswerMapEdge, AnswerMapNode } from './answer-map';
import { AnswerMeasureCalculation, measureDefinition } from './AnswerMeasureCalculation';
import './answer-source-diagram.css';

/** The saved schema and answer determine the diagram; prose is kept as a reference. */
export function AnswerSourceDiagram({
  node,
  edge,
  nodes,
  edges,
  answer,
  snapshot,
  onSelect,
}: {
  node?: AnswerMapNode;
  edge?: AnswerMapEdge;
  nodes: AnswerMapNode[];
  edges: AnswerMapEdge[];
  answer: Answer;
  snapshot?: KnowledgeSnapshot;
  onSelect: (id: string) => void;
}) {
  const { t } = useTranslation('project');
  const table = snapshot?.tables.find((item) => item.id === node?.table);
  const measures =
    answer.spec?.measures.filter((item) => node?.measures.includes(item.label)) ?? [];
  const definitions = measures.map((measure) => measureDefinition(measure, snapshot));
  const targets = new Set(definitions.flatMap((item) => (item.column ? [item.column] : [])));
  const filters = new Set(
    definitions.flatMap((item) =>
      item.filters.filter((filter) => filter.table === node?.table).map((filter) => filter.column),
    ),
  );
  const dimensions =
    answer.spec?.dimensions.filter(
      (item) => item.table === node?.table && (!node.field || item.column === node.field),
    ) ?? [];
  const used = new Set([
    ...targets,
    ...filters,
    ...dimensions.map((item) => item.column),
    ...(table?.key_columns ?? []),
    ...(node?.field ? [node.field] : []),
  ]);
  const columns = table?.columns ?? [];
  const relevant = columns.filter((column) => used.has(column.name));
  const shown = node?.field
    ? columns.filter((column) => column.name === node.field)
    : relevant.length
      ? relevant
      : columns.slice(0, 6);
  const remaining = columns.filter((column) => !shown.includes(column));
  const connections = edges.filter(
    (item) => item.kind === 'join' && (item.from === node?.id || item.to === node?.id),
  );
  const sourceButton = (id: string) => {
    const source = nodes.find((item) => item.id === id);
    return (
      <button className="source-diagram-link" type="button" onClick={() => onSelect(id)}>
        <Database size={17} aria-hidden="true" />
        <span>{source?.label || id}</span>
      </button>
    );
  };
  return (
    <div className="source-diagram">
      {node && (
        <>
          {node.field && (
            <>
              {sourceButton(node.table)}
              <ArrowDown className="source-diagram-arrow" size={18} aria-hidden="true" />
            </>
          )}
          {!node.field && table?.source_name && (
            <div className="source-diagram-location">
              <Database size={14} aria-hidden="true" />
              <span>{table.source_name}</span>
              {table.database && !table.source_name.includes(table.database) && (
                <>
                  <ArrowRight size={13} aria-hidden="true" />
                  <span>{table.database}</span>
                </>
              )}
            </div>
          )}
          <section className="source-diagram-entity">
            <header>
              <Database size={25} aria-hidden="true" />
              <div>
                <small>{t(node.field ? 'explorer.dimension' : 'explorer.visual.source')}</small>
                <h3>{node.label}</h3>
              </div>
            </header>
            {shown.length > 0 && (
              <ul className="source-diagram-fields" aria-label={t('explorer.visual.fields')}>
                {shown.map((column) => (
                  <li
                    key={column.name}
                    data-used={targets.has(column.name) || filters.has(column.name) || undefined}
                  >
                    {table?.key_columns?.includes(column.name) ? (
                      <KeyRound size={14} aria-hidden="true" />
                    ) : (
                      <span className="source-diagram-port" aria-hidden="true" />
                    )}
                    <span>{column.label || column.name}</span>
                    {targets.has(column.name) ? (
                      <small>
                        <Sigma size={12} aria-hidden="true" />
                        {t('explorer.visual.target')}
                      </small>
                    ) : filters.has(column.name) ? (
                      <small>
                        <ListFilter size={12} aria-hidden="true" />
                        {t('basis.condition')}
                      </small>
                    ) : table?.key_columns?.includes(column.name) ? (
                      <small>{t('explorer.visual.identity')}</small>
                    ) : null}
                  </li>
                ))}
              </ul>
            )}
            {remaining.length > 0 && (
              <details className="source-diagram-more">
                <summary>{t('explorer.visual.moreFields', { count: remaining.length })}</summary>
                <ul className="source-diagram-fields">
                  {remaining.map((column) => (
                    <li key={column.name}>
                      <span className="source-diagram-port" aria-hidden="true" />
                      <span>{column.label || column.name}</span>
                    </li>
                  ))}
                </ul>
              </details>
            )}
          </section>
          {(measures.length > 0 || dimensions.length > 0) && (
            <ArrowDown className="source-diagram-arrow" size={20} aria-hidden="true" />
          )}
          {measures.map((measure) => (
            <section
              className="source-diagram-measure"
              key={measure.label}
              aria-label={measure.label}
            >
              <header>
                <Sigma size={16} aria-hidden="true" />
                <h4>{measure.label}</h4>
              </header>
              <AnswerMeasureCalculation
                measure={measure}
                measures={answer.spec?.measures}
                snapshot={snapshot}
              />
            </section>
          ))}
          {dimensions.map((dimension) => (
            <div className="source-diagram-group" key={dimension.label}>
              <GitBranch size={18} aria-hidden="true" />
              <span>{dimension.label}</span>
              <small>{t('explorer.visual.group')}</small>
            </div>
          ))}
          {connections.map((connection) => (
            <div className="source-diagram-connection" key={connection.id}>
              <span>{connection.label || t('explorer.connection')}</span>
              <ArrowDown size={16} aria-hidden="true" />
              {sourceButton(connection.from === node.id ? connection.to : connection.from)}
            </div>
          ))}
          {!shown.length && !measures.length && !dimensions.length && (
            <p className="answer-map-note">{t('explorer.visual.unrecorded')}</p>
          )}
          <details className="source-diagram-reference">
            <summary>{t('explorer.visual.reference')}</summary>
            <p>{node.description || t('explorer.noDefinition')}</p>
          </details>
        </>
      )}
      {edge && (
        <div className="source-diagram-edge">
          {sourceButton(edge.from)}
          <div>
            <ArrowDown size={22} aria-hidden="true" />
            <strong>
              {edge.label ||
                t(edge.kind === 'dimension' ? 'explorer.dimension' : 'explorer.connection')}
            </strong>
          </div>
          <span className="source-diagram-join-key">{edge.columns}</span>
          <ArrowDown size={22} aria-hidden="true" />
          {sourceButton(edge.to)}
          <small>
            {t(edge.kind === 'dimension' ? 'explorer.savedDimension' : 'explorer.savedConnection')}
          </small>
        </div>
      )}
    </div>
  );
}
