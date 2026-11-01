import type { AgentTurn } from '../../lib/agentChat';
import type { Question } from '../../lib/questions';

/** View-only acknowledgement while the original Question projection catches up. */
export function acknowledgedChoices(questions: Question[], turns: AgentTurn[]): Question[] {
  const key = (conversation: string, id: string) => `${conversation}\0${id}`;
  const byId = new Map(
    questions.map((question) => [key(question.conversation_id, question.id), question]),
  );
  const wrappers = new Set(turns.map((turn) => key(turn.conversation_id, turn.id)));
  for (const question of questions) {
    if (question.agent_turn_id) wrappers.add(key(question.conversation_id, question.agent_turn_id));
    // Legacy orchestration kept its result IDs before agent_turn_id was added.
    // A split's own children instead carry parent_id and do prove data intake.
    if (
      question.status !== 'split' &&
      question.parts?.some((id) => {
        const child = byId.get(key(question.conversation_id, id));
        return child && child.parent_id !== question.id;
      })
    )
      wrappers.add(key(question.conversation_id, question.id));
  }
  const acknowledged = new Set<string>();
  for (const question of questions) {
    const previous = question.term_answer?.question_id;
    if (!previous || previous === question.id || question.withheld) continue;
    if (wrappers.has(key(question.conversation_id, question.id))) continue;
    const dataChild =
      (question.agent_turn_id && question.agent_turn_id !== question.id) ||
      (question.parent_id && question.parent_id !== question.id) ||
      question.status === 'answered' ||
      question.status === 'split';
    // An unmarked chat/failed/running record may be only a reply wrapper. Its
    // existence is not proof that the original choice passed data admission.
    if (dataChild) acknowledged.add(key(question.conversation_id, previous));
  }
  let changed = false;
  const presented = questions.map((question) => {
    if (
      question.status !== 'needs_clarification' ||
      question.withheld ||
      question.cancel_requested ||
      !acknowledged.has(key(question.conversation_id, question.id))
    )
      return question;
    changed = true;
    return { ...question, status: 'clarified' as const };
  });
  return changed ? presented : questions;
}
