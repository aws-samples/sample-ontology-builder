import { ArrowRight, Check, Fingerprint, ListFilter, Sigma } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { conditionParts } from '../../lib/condition-words';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { isCondition, measuresOf, type Measure } from '../../lib/questions';
import './answer-measure-calculation.css';

export function measureDefinition(measure: Measure | undefined, snapshot?: KnowledgeSnapshot) {
  const metric = snapshot?.metrics.find((item) => item.id === measure?.metric);
  const table = metric?.table ?? measure?.table;
  const column = metric?.target_column ?? measure?.column;
  const definition = snapshot?.tables.find((item) => item.id === table);
  return {
    table,
    column,
    columnLabel: definition?.columns.find((item) => item.name === column)?.label || column,
    aggregation: metric?.aggregation ?? measure?.aggregation,
    divided: measure?.divide_by || metric?.divide_by,
    filters: [
      ...(metric?.filters ?? []).map((filter) => ({ ...filter, table: metric!.table })),
      ...(measure?.filters ?? []).filter(isCondition),
    ],
  };
}

/** How a condition keeps its column's values: a sign where one says it, then the words. */
export function KeptValues({ op, values }: { op: string; values: readonly unknown[] }) {
  useTranslation('project');
  const { sign, words } = conditionParts(op, values);
  return (
    <>
      {sign && <b>{sign}</b>}
      <strong>{words}</strong>
    </>
  );
}

/** Symbols illustrate an operation, never a sample or a proportion of the answer's rows. */
export function AnswerMeasureCalculation({
  measure,
  measures = [],
  snapshot,
}: {
  measure?: Measure;
  measures?: Measure[];
  snapshot?: KnowledgeSnapshot;
}) {
  const { t } = useTranslation('project');
  const { columnLabel, aggregation, divided, filters } = measureDefinition(measure, snapshot);
  const derived = measure?.derive;
  const operation = derived
    ? t(`explorer.operations.${derived.op}`)
    : divided
      ? t('explorer.operations.ratio')
      : aggregation
        ? t(`basis.aggregation.${aggregation}`, { defaultValue: aggregation })
        : t('basis.notRecorded');
  const operand = derived
    ? measuresOf(derived)
        .map((place) => measures[place]?.label)
        .filter(Boolean)
        .join(' · ')
    : columnLabel || (aggregation === 'count' ? t('explorer.visual.rows') : '');
  const denominator = snapshot?.metrics.find((item) => item.id === divided);
  return (
    <div className="measure-calculation">
      {filters.length > 0 && (
        <div className="measure-calculation-filters" aria-label={t('basis.condition')}>
          <span className="measure-calculation-caption">
            <ListFilter size={14} aria-hidden="true" />
            {t('explorer.visual.keep')}
          </span>
          {filters.map((filter, index) => {
            const label =
              snapshot?.tables
                .find((item) => item.id === filter.table)
                ?.columns.find((item) => item.name === filter.column)?.label || filter.column;
            return (
              <div className="measure-filter" key={index}>
                <span>{label}</span>
                <KeptValues op={filter.op} values={[filter.value].flat()} />
                <Check size={13} aria-hidden="true" />
              </div>
            );
          })}
        </div>
      )}
      <div className="measure-calculation-equation">
        {operand && <span className="measure-calculation-input">{operand}</span>}
        {operand && <ArrowRight size={16} aria-hidden="true" />}
        <span className="measure-calculation-operation">
          {aggregation === 'count_distinct' && !derived && !divided ? (
            <Fingerprint size={22} aria-hidden="true" />
          ) : (
            <Sigma size={22} aria-hidden="true" />
          )}
          <span>
            <strong>{operation}</strong>
            {aggregation === 'count_distinct' && !derived && !divided && (
              <small>{t('explorer.visual.unique')}</small>
            )}
          </span>
        </span>
      </div>
      {divided && (
        <div className="measure-calculation-denominator">
          <span>÷</span>
          <span>{denominator?.label || denominator?.name || divided}</span>
        </div>
      )}
    </div>
  );
}
