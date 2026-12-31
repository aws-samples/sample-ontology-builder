import type { AgentTurn } from '../../lib/agentChat';
import type { Question } from '../../lib/questions';

export type Exchange = { question: Question; turn?: AgentTurn; results: Question[] };

/**
 * A user message, its response and its calculations stay together. Both new records and
 * pre-marker turns work. Split-query descendants follow the same owner; a missing parent
 * never makes an independently readable result disappear.
 */
export function exchangesOf(questions: Question[], turns: AgentTurn[]): Exchange[] {
  const byId = new Map(questions.map((q) => [q.id, q]));
  const owners = new Map<string, string>();
  const agents = new Map(turns.map((t) => [t.id, t]));
  for (const turn of turns) {
    if (byId.has(turn.id)) for (const id of turn.question_ids) owners.set(id, turn.id);
  }
  for (const q of questions) {
    if (q.agent_turn_id && byId.has(q.agent_turn_id)) owners.set(q.id, q.agent_turn_id);
    // Old completed agent turns already saved their result IDs in parts.
    if ((agents.has(q.id) || q.status === 'chat') && q.parts?.length) {
      for (const id of q.parts) owners.set(id, q.id);
    }
  }
  // A split can finish after its parent. Reach all descendants regardless of fetch order.
  for (let pass = 0; pass < questions.length; pass++) {
    let changed = false;
    for (const q of questions) {
      const owner = q.parent_id && owners.get(q.parent_id);
      if (owner && !owners.has(q.id)) {
        owners.set(q.id, owner);
        changed = true;
      }
    }
    if (!changed) break;
  }
  // One that was taken apart is its parts, also while its own record still says it runs: counted
  // among them it would move every one of their numbers.
  const split = new Set(questions.flatMap((q) => q.parent_id || []));
  const resultsByOwner = new Map<string, Question[]>();
  for (const question of questions) {
    const owner = owners.get(question.id);
    if (owner === undefined || question.status === 'split' || split.has(question.id)) continue;
    const results = resultsByOwner.get(owner) ?? [];
    results.push(question);
    resultsByOwner.set(owner, results);
  }
  return questions
    .filter((q) => !owners.has(q.id))
    .map((question) => {
      const results = resultsByOwner.get(question.id) ?? [];
      // Older orchestration repeats the data engine's clarification as its own text.
      // Its actual choice card is shown below, once, with all original reply actions.
      const repeatedChoice =
        question.status === 'chat' &&
        question.answer?.message &&
        results.some((q) => q.answer?.clarification?.question === question.answer?.message);
      return {
        question:
          repeatedChoice && question.answer
            ? { ...question, answer: { ...question.answer, message: '' } }
            : question,
        turn: agents.get(question.id),
        results,
      };
    });
}
