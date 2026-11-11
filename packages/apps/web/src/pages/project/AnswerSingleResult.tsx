import { ArrowDown, CalendarRange, Database, Filter, Sigma, Table2 } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { answerBasis } from '../../lib/answer-basis';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { Answer } from '../../lib/questions';
import type { BoardValue } from './answer-board';
import type { AnswerMapNode } from './answer-map';
import type { MapSelection } from './AnswerMap';
import { CalculationAvailability, recountNote } from './CalculationAvailability';
import './answer-single-result.css';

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
  const metric = snapshot?.metrics.find((item) => item.id === measure?.metric);
  const aggregation =
    measure?.derive || measure?.divide_by || metric?.divide_by
      ? undefined
      : (metric?.aggregation ?? measure?.aggregation);
  const sources = nodes.filter((node) => !node.field);
  const conditions = basis.read?.conditions ?? [];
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
      {recount && absent && (
        <div className="answer-single-request">
          <CalendarRange size={16} aria-hidden="true" />
          <div>
            <small>{t('explorer.board.requestedPeriod')}</small>
            <span>
              {String(absent.params.start)} — {String(absent.params.end)}
            </span>
          </div>
          <strong>{t('explorer.board.noData')}</strong>
        </div>
      )}
      <div className="answer-single-flow">
        <div className="answer-single-sources">
          <span className="answer-single-label">{t('basis.tables')}</span>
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
                  {node.sourceLabel !== node.label && <small>{node.sourceLabel}</small>}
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
              {conditions.length > 0 &&
                (periods.length ? (
                  <details className="answer-single-conditions">
                    <summary>{t('explorer.conditions')}</summary>
                    {conditions.map((condition, index) => (
                      <p key={index}>{condition}</p>
                    ))}
                  </details>
                ) : (
                  <div className="answer-single-conditions">
                    {conditions.map((condition, index) => (
                      <p key={index}>{condition}</p>
                    ))}
                  </div>
                ))}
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
          <div className="answer-single-operation">
            <ArrowDown size={22} aria-hidden="true" />
            {aggregation && (
              <span>
                <Sigma size={15} aria-hidden="true" />
                {t(`basis.aggregation.${aggregation}`, { defaultValue: aggregation })}
              </span>
            )}
          </div>
        )}
        <button
          type="button"
          className="answer-board-value answer-single-value"
          aria-label={t('explorer.board.selectValue', { label: value.label, value: value.exact })}
          aria-pressed={selectedValue}
          onClick={() => onSelectValue(value)}
        >
          <span>{value.label}</span>
          <strong>{value.exact}</strong>
          {value.detail && <small>{value.detail}</small>}
        </button>
      </div>
      {answer.notes.some((note) => note.code.startsWith('period.')) && (
        <details className="answer-single-note">
          <summary>{t('explorer.board.periodDetails')}</summary>
          <CalculationAvailability answer={answer} />
        </details>
      )}
      {answer.read && !answer.read.joins_complete && (
        <p className="answer-map-note">{t('basis.joinsIncomplete')}</p>
      )}
    </section>
  );
}
