import { ChevronDown, Table2 } from 'lucide-react';
import { useId, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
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

function cells(line: string) {
  return line
    .trim()
    .replace(/^\||\|$/g, '')
    .split('|')
    .map((s) => s.trim());
}

/** A conservative display check, never a recalculation. If the writer left
 * only headings, criteria or a shortened comparison, keep the sources open.
 * Two identically headed result sets cannot be assigned by their headings. */
function showsRows(message: string, results: Question[]) {
  const headers = new Set<string>();
  for (const { answer } of results) {
    if (!answer) return false;
    const key = JSON.stringify(
      answer.columns.map((s) => s.trim().normalize().toLowerCase()).sort(),
    );
    if (headers.has(key)) return false;
    headers.add(key);
  }

  const lines = message.split('\n');
  if (lines.some((line) => /^\s*(?:```|~~~)/.test(line))) return false;
  // An unrelated table of the same height is not a reason to fold a
  // result. Look for every entry of at least one varying source column
  // among displayed cells or the categories of a breakdown.
  const entries = new Set<string>();
  for (const line of lines) {
    const item = /^\s*[-*+]\s+([^\s:：][^:：]*)[:：]\s*\d/.exec(line);
    if (item) entries.add(item[1].trim());
  }
  let longest = 0;
  for (let i = 1; i < lines.length; i++) {
    if (!lines[i].includes('|') || !lines[i - 1].includes('|')) continue;
    const rule = cells(lines[i]);
    if (rule.length < 2 || !rule.every((cell) => /^:?-+:?$/.test(cell))) continue;
    if (cells(lines[i - 1]).length !== rule.length) return false;
    let rows = 0;
    for (let j = i + 1; j < lines.length && lines[j].includes('|'); j++) {
      const row = cells(lines[j]);
      if (row.length !== rule.length || !row.some((s) => /^[*`\s]*[+−-]?\d/.test(s))) break;
      for (const entry of row) entries.add(entry.replace(/^[*`]{1,3}|[*`]{1,3}$/g, ''));
      rows++;
    }
    if (!rows) return false;
    longest = Math.max(longest, rows);
    i += rows;
  }
  return results.every(({ answer }) => {
    if (!answer || answer.rows.length > longest) return false;
    return (
      answer.rows.length === 1 ||
      answer.columns.some((_, index) => {
        const values = new Set(answer.rows.map((r) => r[index]?.trim()));
        return values.size > 1 && [...values].every((value) => value && entries.has(value));
      })
    );
  });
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
    !results.some(({ answer }) => (answer?.rows.length ?? 0) > 1) ||
    !showsRows(question.answer.message, results)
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
