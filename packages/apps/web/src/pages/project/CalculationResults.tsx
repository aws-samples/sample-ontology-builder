import { PanelRightOpen, Table2, TriangleAlert } from 'lucide-react';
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
import type { PlanHeading } from './CurrentCalculation';
import { checksOf } from './note-group';
import { DocumentsSay, sharedDocuments } from './DocumentsSay';
import type { ConversationProgress } from './conversation-progress';
import { HEEDED_NOTES } from './report-results';
import type { ResultsView } from './useThreadScreen';

/** Whether an answer's own report has all there is of its request, each of it settled: none
 * failed, waits for its reader or could not be confirmed, and none stands in another exchange. */
export function reportsAll(
  { question, turn, results }: Exchange,
  progress?: ConversationProgress,
): progress is ConversationProgress {
  return Boolean(
    progress &&
    !progress.preparing &&
    !progress.pending.length &&
    !progress.running.length &&
    !progress.failed.length &&
    !progress.cancelled.length &&
    !progress.unavailable.length &&
    !progress.unconfirmed.length &&
    question.status === 'chat' &&
    question.answer?.message.trim() &&
    !question.withheld &&
    !question.projection_scope &&
    !question.cancel_requested &&
    turn?.status === 'completed' &&
    !turn.withheld &&
    !turn.cancel_requested &&
    results.length > 1 &&
    results.length === progress.answered.length + progress.empty.length,
  );
}

/** Whether the explanation of an answer may draw its own figures, bars and rank lines
 * (AnswerReport): every result is whole, checked and told without a reservation, so what the
 * words say of them can be held to them. */
export function canSummarize(exchange: Exchange, progress?: ConversationProgress) {
  const { question, turn, results } = exchange;
  if (
    !reportsAll(exchange, progress) ||
    new Set(results.map((q) => q.id)).size !== results.length ||
    results.some(
      (q) =>
        q.projection_scope ||
        q.project_id !== question.project_id ||
        q.conversation_id !== question.conversation_id ||
        (q.agent_turn_id && q.agent_turn_id !== turn?.id) ||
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
      !answer.notes.some(({ code }) => HEEDED_NOTES.has(code)),
  );
}

/**
 * One line under a report: the way into its results one by one, how many of what they say is
 * to be checked, and the documents they stand on. While others are still counted it opens
 * those there are, without saying how many that will be.
 */
export function ResultActions({
  results,
  settled,
  headings,
  snapshot,
  onOpen,
}: {
  results: Question[];
  settled: boolean;
  /** The number and the title each has in the report. */
  headings?: ReadonlyMap<string, PlanHeading>;
  snapshot?: KnowledgeSnapshot;
  onOpen?: (view: ResultsView) => void;
}) {
  const { t } = useTranslation('agent');
  const { t: project } = useTranslation('project');
  const checks = results.reduce((n, { answer }) => n + checksOf(answer).length, 0);
  const cited = results.filter(({ answer }) => answer?.evidence?.length);
  // Of one of them only, they are its own; of several that cannot be put together, each
  // result's are read with it on the desk.
  const sources =
    sharedDocuments(results, snapshot, headings) ??
    (cited.length === 1
      ? [{ id: cited[0].id, label: '', evidence: cited[0].answer!.evidence! }]
      : null);
  if (!results.length) return null;
  return (
    <div className="calculation-summary">
      <button
        type="button"
        className="calculation-results-toggle"
        aria-haspopup="dialog"
        onClick={() => onOpen?.('result')}
      >
        <Table2 size={15} aria-hidden="true" />
        <span>
          {settled
            ? t(sources ? 'results.tables' : 'results.summary', {
                count: results.length,
              })
            : t('results.open')}
        </span>
        <PanelRightOpen size={15} aria-hidden="true" />
      </button>
      {results.some((item) => item.answer?.engine === 'direct') && (
        <small className="calculation-results-path">{t('results.direct')}</small>
      )}
      {checks > 0 && (
        <button
          type="button"
          className="calculation-results-check"
          aria-haspopup="dialog"
          onClick={() => onOpen?.('checks')}
        >
          <TriangleAlert size={14} aria-hidden="true" />
          {project('answer.notesToCheck', { count: checks })}
        </button>
      )}
      {sources && <DocumentsSay sources={sources} />}
    </div>
  );
}
