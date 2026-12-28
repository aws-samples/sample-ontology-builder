import i18n from '../../i18n';
import { outcomeOfAnswer } from '../../lib/answer-quality';
import { jobError } from '../../lib/jobs';
import { sayNote, sayNoteText, type Note } from '../../lib/notes';
import type { Question } from '../../lib/questions';
import { sayRefusal } from '../../lib/refusals';
import { NO_DATA_NOTES } from './result-form';

/** The refusal codes of the plan's own mistake on a question (core/query/answer.py). */
const PLAN_MISTAKES = new Set(['plan.crash', 'plan.render_mismatch']);
const RECORD_SCOPE_REFUSALS = new Set(['records.source_required', 'records.population_unverified']);

/**
 * Days the data holds none of are a notice, not a problem: refused coded as such since
 * 2026-12-08 (core/query/answer.py), the note alone before.
 */
export function unavailableData({ status, answer }: Question): Note | undefined {
  return status === 'not_answerable' &&
    (!answer?.refusal || NO_DATA_NOTES.includes(answer.refusal.code))
    ? answer?.notes.find((note) => NO_DATA_NOTES.includes(note.code))
    : undefined;
}

/** Why a question has no answer, as its card and its copy say it in the reader's language. */
export function answerProblem(question: Question): string {
  const t = i18n.getFixedT(null, 'project');
  const notes = i18n.getFixedT(null, 'notes');
  const { answer, status } = question;
  const code = answer?.refusal?.code ?? '';
  if (RECORD_SCOPE_REFUSALS.has(code)) return t('answer.recordScopeUnverified');
  if (status === 'not_answerable' && answer && outcomeOfAnswer(answer) === 'unconfirmed')
    return t('answer.unconfirmedEmpty');
  // The plan's own mistake (core/query/answer.py _PLAN_CRASHED) is said as what it is, in
  // the reader's language: an internal error, kept with the question.
  if (PLAN_MISTAKES.has(code)) return t('answer.internalError');
  const refusal = sayRefusal(i18n.getFixedT(null, 'refusals'), answer?.refusal);
  if (refusal !== undefined) return refusal;
  const noData = unavailableData(question);
  if (noData) return sayNote(notes, noData);
  const diagnostic = jobError(sayNoteText(notes, question.error, answer?.notes ?? []));
  return status === 'not_answerable'
    ? diagnostic || t('answer.cannotAnswer')
    : t('answer.failed', { error: diagnostic });
}
