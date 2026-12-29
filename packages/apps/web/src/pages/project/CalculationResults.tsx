import { ChevronDown, Table2 } from 'lucide-react';
import { useId, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { relatedRecordsPopulation } from '../../lib/answer-population';
import { outcomeOfAnswer } from '../../lib/answer-quality';
import type { Question } from '../../lib/questions';
import type { Exchange } from './agent-thread';
import { assumedNotes, leftOutNotes } from './AnswerAssumptions';
import { availabilityNotes } from './CalculationAvailability';
import { noteGroup } from './note-group';
import type { ConversationProgress } from './conversation-progress';

/** Older replies can contain a Markdown header and rule with no data beneath
 * them. Keep their actual result cards in sight. */
function hasMissingRows(message: string) {
  const lines = message.split('\n');
  return lines.some(
    (line, i) =>
      line.includes('|') &&
      lines[i - 1]?.includes('|') &&
      !lines[i + 1]?.includes('|') &&
      line
        .trim()
        .replace(/^\||\|$/g, '')
        .split('|')
        .every((cell) => /^:?-+:?$/.test(cell.trim())),
  );
}

/** Leave warnings, choices, partial results and missing answers in the thread. */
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
    question.cancel_requested ||
    turn?.status !== 'completed' ||
    turn.withheld ||
    turn.cancel_requested ||
    results.length < 2 ||
    results.length !== progress.answered.length ||
    hasMissingRows(question.answer.message) ||
    !results.some(({ answer }) => (answer?.rows.length ?? 0) > 1)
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
  basis,
  children,
}: {
  results: Question[];
  fold: boolean;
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
  const panel = useId();
  const [open, setOpen] = useState(false);
  const keepOpen = fold ? undefined : () => setOpen(true);
  return (
    <div className={fold ? 'calculation-results' : 'calculation-results-inline'}>
      {fold && (
        <button
          type="button"
          className="calculation-results-toggle"
          aria-controls={panel}
          aria-expanded={open}
          onClick={() => setOpen(!open)}
        >
          <Table2 size={15} aria-hidden="true" />
          <span>{t('results.summary', { count: results.length })}</span>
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
