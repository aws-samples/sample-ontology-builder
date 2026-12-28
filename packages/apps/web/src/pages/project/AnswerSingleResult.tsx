import { ArrowDown, CalendarRange, ChevronRight, Database, Filter, Table2 } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { answerBasis } from '../../lib/answer-basis';
import { besidePeriod } from '../../lib/condition-words';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { Answer } from '../../lib/questions';
import type { BoardValue } from './answer-board';
import type { AnswerMapNode } from './answer-map';
import type { MapSelection } from './AnswerMap';
import { CalculationAvailability, recountNote } from './CalculationAvailability';
import { AnswerMeasureCalculation, KeptValues } from './AnswerMeasureCalculation';
import './answer-single-result.css';
import { AnswerAssumptions } from './AnswerAssumptions';

/** A single result needs its actual scope, not an empty comparison board. */
export function AnswerSingleResult({
  answer,
  snapshot,
  nodes,
  value,
  selected,
  selectedValue,
  onSelect,
  onSelectValue,
  onOpenData,
}: {
  answer: Answer;
  snapshot?: KnowledgeSnapshot;
  nodes: AnswerMapNode[];
  value: BoardValue;
  selected: MapSelection;
  selectedValue: boolean;
  onSelect: (selection: MapSelection) => void;
  onSelectValue: (value: BoardValue) => void;
  onOpenData: () => void;
}) {
  const { t } = useTranslation('project');
  const basis = answerBasis(answer, snapshot);
  const recount = recountNote(answer);
  const absent = answer.notes.find(
    (note) =>
      ['period.no_data', 'period.no_data_before'].includes(note.code) &&
      typeof note.params.start === 'string' &&
      typeof note.params.end === 'string',
  );
  const periods = recount
    ? [{ start: String(recount.params.start), end: String(recount.params.end) }]
    : (answer.read?.periods.filter((period) => period.start || period.end) ?? []);
  const measure = answer.spec?.measures.find((item) => item.label === answer.columns[value.column]);
  const sources = nodes.filter((node) => !node.field);
  // The dates above the conditions are not said again as one of them.
  const conditions = periods.reduce(
    (left, { start, end }) => besidePeriod(left, start && end ? { start, end } : null),
    answer.read?.filters ?? [],
  );
  const rules = basis.read?.rules ?? [];
  const hasScope = periods.length > 0 || conditions.length > 0 || rules.length > 0;
  return (
    <section className="answer-board answer-single" aria-label={t('explorer.board.title')}>
      <header className="answer-single-heading">
        <strong>{t('explorer.board.resultBasis')}</strong>
        <button type="button" onClick={onOpenData}>
          <Table2 size={14} />
          {t('explorer.board.table')}
        </button>
      </header>
      <h3 className="answer-single-title">{value.label}</h3>
      {recount && absent && (
        <div className="answer-single-request">
          <CalendarRange size={16} aria-hidden="true" />
          <div>
            <small>{t('explorer.board.requestedPeriod')}</small>
            <span>
              {String(absent.params.start)} ~ {String(absent.params.end)}
            </span>
          </div>
          <strong>{t('explorer.board.noData')}</strong>
        </div>
      )}
      <div className="answer-single-flow">
        <div className="answer-single-sources">
          <span className="answer-single-label">{t('explorer.visual.source')}</span>
          <div>
            {sources.map((node) => (
              <button
                type="button"
                key={node.id}
                className="answer-board-source answer-single-source"
                aria-label={`${node.label} · ${node.sourceLabel}`}
                aria-pressed={selected?.kind === 'node' && selected.id === node.id}
                onClick={() => onSelect({ kind: 'node', id: node.id })}
              >
                <Database size={22} aria-hidden="true" />
                <span>
                  <strong>{node.label}</strong>
                </span>
              </button>
            ))}
            {!sources.length && (
              <span className="answer-map-note">
                {t(answer.read ? 'basis.noTables' : 'basis.notRecorded')}
              </span>
            )}
          </div>
        </div>
        {hasScope && (
          <>
            {sources.length > 0 && <ArrowDown className="answer-single-arrow" aria-hidden="true" />}
            <div className="answer-single-scope">
              <div className="answer-single-label">
                <Filter size={15} aria-hidden="true" />
                {t('explorer.board.appliedScope')}
              </div>
              {periods.map((period, index) => (
                <div className="answer-single-period" key={index}>
                  <span>
                    {t(recount ? 'explorer.board.recountedPeriod' : 'explorer.board.appliedPeriod')}
                  </span>
                  <div>
                    <time>{period.start || '…'}</time>
                    <span aria-hidden="true" />
                    <time>{period.end || '…'}</time>
                  </div>
                </div>
              ))}
              {conditions.length > 0 && (
                <div className="answer-single-conditions">
                  {conditions.map((filter, index) => (
                    <div className="measure-filter" key={index}>
                      <span>{filter.column_label || filter.column}</span>
                      <KeptValues op={filter.op} values={filter.values} />
                    </div>
                  ))}
                </div>
              )}
              {rules.length > 0 && (
                <details className="answer-single-conditions">
                  <summary>{t('basis.leftOut')}</summary>
                  {rules.map((rule, index) => (
                    <p key={index}>{rule}</p>
                  ))}
                </details>
              )}
            </div>
          </>
        )}
        {(sources.length > 0 || hasScope) && (
          <ArrowDown className="answer-single-arrow" size={18} aria-hidden="true" />
        )}
        {measure && (
          <div className="answer-single-operation">
            <AnswerMeasureCalculation
              measure={measure}
              measures={answer.spec?.measures}
              snapshot={snapshot}
            />
          </div>
        )}
        <button
          type="button"
          className="answer-board-value answer-single-value"
          aria-label={t('explorer.board.selectValue', { label: value.label, value: value.exact })}
          aria-pressed={selectedValue}
          onClick={() => onSelectValue(value)}
        >
          <span>{t('explorer.visual.openResult')}</span>
          <ChevronRight size={15} aria-hidden="true" />
        </button>
      </div>
      {answer.notes.some((note) => note.code.startsWith('period.')) && (
        <details className="answer-single-note">
          <summary>{t('explorer.board.periodDetails')}</summary>
          <CalculationAvailability answer={answer} />
        </details>
      )}
      <AnswerAssumptions answer={answer} />
      {answer.read && !answer.read.joins_complete && (
        <p className="answer-map-note">{t('basis.joinsIncomplete')}</p>
      )}
    </section>
  );
}
