import { ArrowRight, ChevronRight, Database, Fingerprint, Sigma, Table2 } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { isCondition, type Answer } from '../../lib/questions';
import type { BoardValue } from './answer-board';
import type { AnswerMapNode } from './answer-map';
import type { MapSelection } from './AnswerMap';
import './answer-measure-origins.css';

/** Independent measures explain their own recorded origins, without inventing a shared whole. */
export function AnswerMeasureOrigins({
  answer,
  snapshot,
  values,
  nodes,
  onSelect,
  onSelectValue,
  onOpenData,
}: {
  answer: Answer;
  snapshot?: KnowledgeSnapshot;
  values: BoardValue[];
  nodes: AnswerMapNode[];
  onSelect: (selection: MapSelection) => void;
  onSelectValue: (value: BoardValue) => void;
  onOpenData: () => void;
}) {
  const { t } = useTranslation('project');
  return (
    <section className="answer-board answer-measure-origins" aria-label={t('explorer.board.title')}>
      <header className="measure-origins-heading">
        <h3>{t('explorer.origins.title')}</h3>
        <button type="button" onClick={onOpenData}>
          <Table2 size={13} aria-hidden="true" />
          {t('explorer.board.table')}
        </button>
      </header>
      <p className="measure-origins-intro">{t('explorer.origins.intro')}</p>
      {values.map((value) => {
        const measure =
          answer.spec?.measures.find((item) => item.label === answer.columns[value.column]) ??
          answer.spec?.measures[value.column];
        const metric = snapshot?.metrics.find((item) => item.id === measure?.metric);
        const sources = nodes.filter(
          (node) => !node.field && node.measures.includes(measure?.label ?? value.label),
        );
        const table = metric?.table ?? measure?.table;
        const column = metric?.target_column ?? measure?.column;
        const columnLabel =
          snapshot?.tables
            .find((item) => item.id === table)
            ?.columns.find((item) => item.name === column)?.label || column;
        const derived = measure?.derive;
        const divided = measure?.divide_by || metric?.divide_by;
        const aggregation = metric?.aggregation ?? measure?.aggregation;
        const operation = derived
          ? t(`explorer.operations.${derived.op}`)
          : divided
            ? t('explorer.operations.ratio')
            : aggregation
              ? t(`basis.aggregation.${aggregation}`, { defaultValue: aggregation })
              : t('basis.notRecorded');
        const operands = derived
          ? [
              answer.spec?.measures[derived.of]?.label,
              answer.spec?.measures[derived.other ?? -1]?.label,
            ].filter(Boolean)
          : [];
        const filters = [
          ...(metric?.filters ?? []).map((filter) => ({ ...filter, table: metric!.table })),
          ...(measure?.filters ?? []).filter(isCondition),
        ].map((filter) => {
          const label =
            snapshot?.tables
              .find((item) => item.id === filter.table)
              ?.columns.find((item) => item.name === filter.column)?.label || filter.column;
          return {
            label,
            op: filter.op,
            value: Array.isArray(filter.value) ? filter.value.join(', ') : String(filter.value),
          };
        });
        return (
          <section className="measure-origin" key={value.id} aria-label={value.label}>
            <button
              type="button"
              className="measure-origin-title"
              aria-label={t('explorer.board.selectValue', {
                label: value.label,
                value: value.exact,
              })}
              onClick={() => onSelectValue(value)}
            >
              <strong>{value.label}</strong>
              <ChevronRight size={15} aria-hidden="true" />
            </button>
            <div className="measure-origin-flow">
              <div className="measure-origin-sources">
                {derived ? (
                  operands.map((label, index) => <span key={index}>{label}</span>)
                ) : sources.length ? (
                  sources.map((source) => (
                    <button
                      type="button"
                      key={source.id}
                      aria-label={`${source.label} · ${source.sourceLabel}`}
                      onClick={() => onSelect({ kind: 'node', id: source.id })}
                    >
                      <Database size={15} aria-hidden="true" />
                      <span>{source.label}</span>
                    </button>
                  ))
                ) : (
                  <span className="measure-origin-unknown">{t('explorer.origins.unrecorded')}</span>
                )}
              </div>
              <ArrowRight className="measure-origin-arrow" size={16} aria-hidden="true" />
              <button
                type="button"
                className="measure-origin-operation"
                aria-label={t('explorer.origins.inspect', { label: value.label })}
                onClick={() => onSelectValue(value)}
              >
                {aggregation === 'count_distinct' && !derived && !divided ? (
                  <Fingerprint size={20} aria-hidden="true" />
                ) : (
                  <Sigma size={16} aria-hidden="true" />
                )}
                <span>
                  <strong>{operation}</strong>
                  {!derived && !divided && columnLabel && <small>{columnLabel}</small>}
                </span>
              </button>
            </div>
            {filters.length > 0 && (
              <div className="measure-origin-filters" aria-label={t('basis.condition')}>
                {filters.map((filter, index) => (
                  <div className="measure-filter" key={index}>
                    <span>{filter.label}</span>
                    <b>{filter.op}</b>
                    <strong>{filter.value}</strong>
                  </div>
                ))}
              </div>
            )}
          </section>
        );
      })}
    </section>
  );
}
