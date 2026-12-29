import { ChevronDown, Table2 } from 'lucide-react';
import { useId, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { resultForm } from './result-form';
import { answerColumns, cellText } from '../../lib/answer-columns';
import { answerTrend } from '../../lib/answer-trend';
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
 * only headings or criteria, display the original tables inside the report.
 * Two identically headed result sets cannot be assigned by their headings. */
export function showsRows(message: string, results: Question[]) {
  if (!results.some(({ answer }) => (answer?.rows.length ?? 0) > 1)) return false;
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
  // Keep row boundaries across separate tables and category lists.
  const lists: string[][] = [];
  const tables: string[][][] = [];
  for (const line of lines) {
    const item = /^\s*[-*+]\s+([^\s:：][^:：]*)[:：]\s*(\d+)[\p{L}]*\s*$/u.exec(line);
    if (item) lists.push([item[1].trim(), item[2]]);
  }
  if (lists.length) tables.push(lists);
  for (let i = 1; i < lines.length; i++) {
    if (!lines[i].includes('|') || !lines[i - 1].includes('|')) continue;
    const rule = cells(lines[i]);
    if (rule.length < 2 || !rule.every((cell) => /^:?-+:?$/.test(cell))) continue;
    if (cells(lines[i - 1]).length !== rule.length) return false;
    const rows: string[][] = [];
    for (let j = i + 1; j < lines.length && lines[j].includes('|'); j++) {
      const row = cells(lines[j]);
      if (row.length !== rule.length || !row.some((s) => /^[*`\s]*[+−-]?\d/.test(s))) break;
      rows.push(row.map((s) => s.replace(/^[*`]{1,3}|[*`]{1,3}$/g, '')));
    }
    if (!rows.length) return false;
    tables.push(rows);
    i += rows.length;
  }
  const tokens = (line: string) =>
    new Set(
      (line.replaceAll('−', '-').match(/[+-]?\d+(?:,\d{3})*(?:\.\d+)?%?/gu) ?? []).map((n) =>
        n
          .replaceAll(',', '')
          .replace(/(\.\d*?)0+(?=%?$)/u, '$1')
          .replace(/\.(?=%?$)/u, ''),
      ),
    );
  const prose = tokens(lines.filter((l) => !l.includes('|')).join(' '));
  const printed = tables.map((table) =>
    table.map((row) => ({ row, values: tokens(row.join(' ')) })),
  );
  return results.every(({ answer }) => {
    if (!answer) return false;
    const formats = answerColumns(answer);
    const measured = formats.findIndex((f) => f.kind === 'measure');
    if (answerTrend(answer, formats, measured)) return false;
    const numeric = answer.rows.map((row) =>
      row.map((value, i) => {
        if (!value || !/^[+-]?\d+(?:\.\d+)?$/u.test(value)) return null;
        const f = formats[i];
        return [...tokens(cellText(value, f, f.decimals == null))][0];
      }),
    );
    if (answer.rows.length === 1) return numeric[0].every((n) => n && prose.has(n));
    // A shared label in a shortened answer is not coverage. Use one
    // distinct text column and verify its numbers on the same printed row.
    const keys = answer.columns
      .map((_, i) => i)
      .filter(
        (i) =>
          new Set(answer.rows.map((r) => r[i])).size === answer.rows.length &&
          numeric.every((r) => !r[i]),
      );
    if (!keys.length) return false;
    const stable = numeric[0].map((n, i) => n && prose.has(n) && numeric.every((r) => r[i] === n));
    return printed.some(
      (table) =>
        table.length >= answer.rows.length &&
        keys.some((key) =>
          answer.rows.every((row, i) => {
            const name = row[key]?.trim();
            if (!name) return false;
            const match = table.filter((t) => t.row.includes(name));
            return (
              match.length === 1 &&
              numeric[i].some(Boolean) &&
              numeric[i].every((n, j) => !n || stable[j] || match[0].values.has(n))
            );
          }),
        ),
    );
  });
}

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
        answer.rows.length > 24 ||
        answer.rows.some((row) => row.length !== answer.columns.length) ||
        new Set(answer.columns).size !== answer.columns.length ||
        ['beside', 'empty', 'unconfirmed'].includes(resultForm(answer, answerColumns(answer))),
    ) ||
    results.reduce(
      (total, q) => total + (q.answer?.rows.length ?? 0) * (q.answer?.columns.length ?? 0),
      0,
    ) > 300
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
