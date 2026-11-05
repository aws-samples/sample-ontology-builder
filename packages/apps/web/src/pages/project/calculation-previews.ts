import type { AgentTurn } from '../../lib/agentChat';
import type { LiveTurn } from '../../lib/agentProgress';
import type { Question } from '../../lib/questions';
import { newestQuestion } from '../../lib/question-cache';
import { outcomeOfAnswer } from '../../lib/answer-quality';
import { calculationPreviewAlive } from '../../lib/calculation-preview-clock';
import { certifiedResults } from './certified-results';

/** A preview needs both a current turn reference and a current, scoped question.
 * Neither cached event bytes nor an old preview ID can authorize its own display. */
export function calculationPreviews(
  question: Question,
  turn: AgentTurn | undefined,
  results: Question[],
  live: LiveTurn | undefined,
  now: number,
): Question[] {
  if (
    !turn ||
    !['queued', 'running'].includes(turn.status) ||
    question.withheld ||
    turn.withheld ||
    question.cancel_requested ||
    turn.cancel_requested ||
    ['failed', 'cancelled'].includes(question.status)
  )
    return [];
  const finalized = new Set(
    certifiedResults(question, turn, results, live).map((result) => result.id),
  );
  const found: Question[] = [];
  for (const ref of turn.calculation_previews ?? []) {
    if (finalized.has(ref.part_id)) continue;
    const saved = results.find((result) => result.id === ref.part_id);
    if (saved && (saved.withheld || saved.cancel_requested || saved.status !== 'running')) continue;
    const event = live?.previews?.find(
      (event) =>
        event.turn_id === turn.id &&
        event.part_id === ref.part_id &&
        event.call_id === ref.call_id &&
        event.preview_id === ref.preview_id &&
        event.question.id === ref.part_id,
    );
    const current = event ? newestQuestion(event.question, saved) : saved;
    const preview = current?.calculation_preview;
    if (
      !current ||
      !preview ||
      current.status !== 'running' ||
      current.agent_turn_id !== turn.id ||
      current.cancel_requested ||
      current.withheld ||
      preview.id !== ref.preview_id ||
      preview.revision > (current.revision ?? 0) ||
      !calculationPreviewAlive(current, now) ||
      preview.answer.status !== 'answered' ||
      preview.answer.clarification ||
      outcomeOfAnswer(preview.answer) === 'unconfirmed' ||
      preview.answer.notes.some((note) =>
        ['across.figures_unmet', 'service.assumed'].includes(note.code),
      )
    )
      continue;
    found.push(current);
  }
  return found;
}
