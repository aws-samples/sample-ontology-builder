import type { AgentTurn } from '../../lib/agentChat';
import type { LiveTurn } from '../../lib/agentProgress';
import type { Question } from '../../lib/questions';
import { outcomeOfAnswer } from '../../lib/answer-quality';

/** Stream events are retained across renders. A cached event can advance an
 * unfinished child only within its original access scope. A fresh GET can
 * restore access; that is handled when the lifecycle receives it. */
export function projectedPart(
  parent: Question,
  saved: Question | undefined,
  event: Question | undefined,
): Question | undefined {
  const project = parent.project_id ?? saved?.project_id;
  for (const row of [saved, event]) {
    if (
      row &&
      (row.conversation_id !== parent.conversation_id ||
        (project && row.project_id && row.project_id !== project))
    )
      return;
  }
  if (!saved || !event) return saved ?? event;
  return saved.status === 'running' &&
    !saved.withheld &&
    !saved.cancel_requested &&
    saved.agent_turn_id === event.agent_turn_id &&
    (saved.projection_scope || '') === (event.projection_scope || '') &&
    saved.revision !== undefined &&
    event.revision !== undefined &&
    event.revision > saved.revision
    ? event
    : saved;
}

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
    const result = projectedPart(question, current.get(ready.part_id), ready.question);
    if (
      !result ||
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
