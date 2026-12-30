import type { Question } from './questions';

const identity = (question: Question) => `${question.conversation_id}\0${question.id}`;

/** Execution never restarts under the same question ID; late reads must not rewind it. */
export function newestQuestion(incoming: Question, previous?: Question): Question {
  if (!previous || identity(incoming) !== identity(previous)) return incoming;
  // Access changes and the server's answer to an optimistic stop remain authoritative.
  if (
    incoming.withheld ||
    ((incoming.projection_scope || previous.projection_scope) &&
      incoming.projection_scope !== previous.projection_scope) ||
    (previous.withheld && !incoming.withheld) ||
    incoming.cancel_requested ||
    incoming.status === 'cancelled' ||
    previous.cancel_requested ||
    previous.status === 'cancelled'
  )
    return incoming;
  const since =
    incoming.revision === undefined || previous.revision === undefined
      ? 0
      : incoming.revision - previous.revision;
  if (since < 0) return previous;
  // A read begun before it settled; written since, it does run again.
  if (incoming.status === 'running' && previous.status !== 'running' && since === 0)
    return previous;
  if (
    previous.status === 'clarified' &&
    incoming.status === 'needs_clarification' &&
    previous.answer?.knowledge_version === incoming.answer?.knowledge_version &&
    JSON.stringify(previous.answer?.clarification) ===
      JSON.stringify(incoming.answer?.clarification) &&
    JSON.stringify(previous.answer?.scope_selection) ===
      JSON.stringify(incoming.answer?.scope_selection)
  )
    return previous;
  return incoming;
}

/** Retain admitted questions that an earlier list request could not yet have observed. */
export function mergeQuestionSnapshot(
  incoming: Question[],
  previous: Question[],
  retainMissing: (question: Question) => boolean,
): Question[] {
  const known = new Map(previous.map((question) => [identity(question), question]));
  const merged = new Map(
    incoming.map((question) => [
      identity(question),
      newestQuestion(question, known.get(identity(question))),
    ]),
  );
  for (const question of previous)
    if (!merged.has(identity(question)) && retainMissing(question))
      merged.set(identity(question), question);
  return [...merged.values()];
}
