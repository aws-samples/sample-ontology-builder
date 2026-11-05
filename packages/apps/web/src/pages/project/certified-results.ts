import type { AgentTurn } from '../../lib/agentChat';
import type { LiveTurn } from '../../lib/agentProgress';
import type { Question } from '../../lib/questions';
import { outcomeOfAnswer } from '../../lib/answer-quality';
import { newestQuestion } from '../../lib/question-cache';

/** A ready event is permission to show this one settled result, never its siblings.
 * A newer stored state can withdraw that permission (including after a reconnect). */
export function certifiedResults(
  question: Question,
  turn: AgentTurn | undefined,
  results: Question[],
  live: LiveTurn | undefined,
): Question[] {
  if (
    !turn ||
    question.withheld ||
    turn.withheld ||
    question.cancel_requested ||
    turn.cancel_requested ||
    ['failed', 'cancelled'].includes(question.status) ||
    ['failed', 'cancelled'].includes(turn.status)
  )
    return [];
  const current = new Map(results.map((result) => [result.id, result]));
  const found = new Map<string, Question>();
  for (const ready of live?.ready ?? []) {
    if (
      ready.turn_id !== turn.id ||
      ready.question.id !== ready.part_id ||
      ready.question.agent_turn_id !== turn.id
    )
      continue;
    const saved = current.get(ready.part_id);
    const result =
      saved && saved.revision !== undefined && ready.question.revision !== undefined
        ? newestQuestion(ready.question, saved)
        : (saved ?? ready.question);
    if (
      result.agent_turn_id !== turn.id ||
      result.status !== 'answered' ||
      result.answer?.status !== 'answered' ||
      result.withheld ||
      result.cancel_requested ||
      result.answer.clarification ||
      outcomeOfAnswer(result.answer) === 'unconfirmed' ||
      result.answer.notes.some((note) =>
        ['across.figures_unmet', 'service.assumed'].includes(note.code),
      )
    )
      continue;
    found.set(result.id, result);
  }
  return [...found.values()];
}
