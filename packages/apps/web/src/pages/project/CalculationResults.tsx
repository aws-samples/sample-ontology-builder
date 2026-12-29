import { ChevronDown, Table2 } from 'lucide-react';
import { useId, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { pairedTrends } from '../../lib/answer-trend';
import { resultForm } from './result-form';
import { answerColumns } from '../../lib/answer-columns';
import { relatedRecordsPopulation } from '../../lib/answer-population';
import { outcomeOfAnswer } from '../../lib/answer-quality';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { Question } from '../../lib/questions';
import type { Exchange } from './agent-thread';
import { assumedNotes, leftOutNotes } from './AnswerAssumptions';
import { availabilityNotes } from './CalculationAvailability';
import { noteGroup } from './note-group';
import { DocumentsSay, sharedDocuments } from './DocumentsSay';
import type { ConversationProgress } from './conversation-progress';

/** A compact report can present the original cells even if the explanation
 * contains no table. A collapsed panel is then only a duplicate of those
 * results, with the detailed evidence and feedback controls. */
export function canSummarize(
  { question, turn, results }: Exchange,
  progress?: ConversationProgress,
) {
  if (
    !progress ||
    progress.preparing ||
    progress.pending.length ||
    progress.running.length ||
    progress.failed.length ||
    progress.cancelled.length ||
    progress.unavailable.length ||
    progress.unconfirmed.length ||
    progress.empty.length ||
    question.status !== 'chat' ||
    !question.answer?.message.trim() ||
    question.withheld ||
    question.projection_scope ||
    question.cancel_requested ||
    turn?.status !== 'completed' ||
    turn.withheld ||
    turn.cancel_requested ||
    results.length < 2 ||
    results.length !== progress.answered.length ||
    new Set(results.map((q) => q.id)).size !== results.length ||
    results.some(
      (q) =>
        q.projection_scope ||
        q.project_id !== question.project_id ||
        q.conversation_id !== question.conversation_id ||
        (q.agent_turn_id && q.agent_turn_id !== turn.id) ||
        q.answer?.knowledge_version !== results[0].answer?.knowledge_version,
    ) ||
    results.some(
      ({ answer }) =>
        !answer ||
        !answer.rows.length ||
        !answer.columns.length ||
        answer.rows.some((row) => row.length !== answer.columns.length) ||
        new Set(answer.columns).size !== answer.columns.length ||
        ['beside', 'empty', 'unconfirmed'].includes(resultForm(answer, answerColumns(answer))),
    ) ||
    results.reduce(
      (total, q) => total + (q.answer?.rows.length ?? 0) * (q.answer?.columns.length ?? 0),
      0,
    ) > 300 ||
    (results.some((q) => (q.answer?.rows.length ?? 0) > 24) &&
      !pairedTrends(results.map((q) => q.answer)))
  )
    return false;

  const complete = new Set(progress.answered.map((item) => item.id));
  return results.every(
    ({ id, status, answer, withheld, cancel_requested }) =>
      complete.has(id) &&
      status === 'answered' &&
      !withheld &&
      !cancel_requested &&
      answer?.status === 'answered' &&
      !answer.clarification &&
      !answer.refusal &&
      !answer.spec?.assumed_terms?.length &&
      outcomeOfAnswer(answer) === 'answered' &&
      !relatedRecordsPopulation(answer) &&
      !leftOutNotes(answer).length &&
      !assumedNotes(answer).length &&
      !availabilityNotes(answer).length &&
      !answer.notes.some(({ code }) =>
        [
          'answer.rows_counted',
          'answer.rows_uncounted',
          'answer.truncated',
          'answer.truncated_newest',
          'across.figures_unmet',
          'service.assumed',
          'join.parent_repeats',
          'membership.overlap',
          'membership.unclassified',
          'membership.subset_totals',
          'rows_in.partial',
          'rows_in.period_partial',
          'rows_in.range_partial',
          'defined.empty',
          'condition.holders',
          'window.rows_partial',
          'answer.asked_unshown',
          'document.route_conflict',
          'document.route_partial',
          'documents.evidence_partial',
        ].includes(code),
      ),
  );
}

/** The same result nodes stay mounted from the first checked row through completion.
 * If a reader has already started using them, leave them open. */
export function CalculationResults({
  results,
  fold,
  snapshot,
  basis,
  children,
}: {
  results: Question[];
  fold: boolean;
  snapshot?: KnowledgeSnapshot;
  basis?: ReactNode;
  children: ReactNode;
}) {
  const { t } = useTranslation('agent');
  const { t: project } = useTranslation('project');
  const checks = fold
    ? results.reduce(
        (n, item) =>
          n + (item.answer?.notes.filter((note) => noteGroup(note) === 'check').length ?? 0),
        0,
      )
    : 0;
  const sources = fold ? sharedDocuments(results, snapshot) : null;
  const panel = useId();
  const [open, setOpen] = useState(false);
  const keepOpen = fold ? undefined : () => setOpen(true);
  return (
    <div className={fold ? 'calculation-results' : 'calculation-results-inline'}>
      {fold && (
        <div className="calculation-summary">
          <button
            type="button"
            className="calculation-results-toggle"
            aria-controls={panel}
            aria-expanded={open}
            onClick={() => setOpen(!open)}
          >
            <Table2 size={15} aria-hidden="true" />
            <span>
              {t(sources ? 'results.tables' : 'results.summary', { count: results.length })}
            </span>
            {results.some((item) => item.answer?.engine === 'direct') && (
              <small>{t('results.direct')}</small>
            )}
            {checks > 0 && (
              <small className="calculation-results-check">
                {project('answer.notesToCheck', { count: checks })}
              </small>
            )}
            <ChevronDown size={15} aria-hidden="true" />
          </button>
          {sources && (
            <DocumentsSay
              key={JSON.stringify(
                results.map((q) => [
                  q.project_id,
                  q.conversation_id,
                  q.id,
                  q.answer?.knowledge_version,
                ]),
              )}
              sources={sources}
            />
          )}
        </div>
      )}
      <div
        id={panel}
        hidden={fold && !open}
        onFocusCapture={keepOpen}
        onPointerDownCapture={keepOpen}
      >
        {fold && basis}
        {children}
      </div>
    </div>
  );
}
