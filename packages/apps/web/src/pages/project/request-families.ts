import type { Question } from '../../lib/questions';
import type { Exchange } from './agent-thread';
import {
  requestInProgress,
  type ConversationProgress,
  type ConversationProgressIndex,
} from './conversation-progress';

export type RequestFamily = {
  owner: Question;
  questions: Question[];
  requestIds: readonly string[];
  progress?: ConversationProgress;
};

/** Presentation ownership follows the same request graph as progress and result barriers. */
export function requestFamilies(
  questions: Question[],
  exchanges: Exchange[],
  index: ConversationProgressIndex,
) {
  const groupedQuestions = new Map<string, Question[]>();
  const groupedExchanges = new Map<string, Exchange[]>();
  for (const question of questions) {
    const key = index.familyKey(question);
    if (!key) continue;
    const group = groupedQuestions.get(key) ?? [];
    group.push(question);
    groupedQuestions.set(key, group);
  }
  for (const exchange of exchanges) {
    const key = index.familyKey(exchange.question);
    if (!key) continue;
    const group = groupedExchanges.get(key) ?? [];
    group.push(exchange);
    groupedExchanges.set(key, group);
  }
  const families: RequestFamily[] = [];
  const byQuestion = new Map<string, RequestFamily>();
  const heldIds = new Set<string>();
  for (const [key, members] of groupedExchanges) {
    const owner =
      members.find((entry) => !entry.question.term_answer)?.question ?? members[0].question;
    const progress = index.read(owner);
    const entries = groupedQuestions.get(key) ?? [];
    const requestIds = progress?.requestIds ?? entries.map((entry) => entry.id);
    const family: RequestFamily = { owner, questions: entries, requestIds, progress };
    families.push(family);
    for (const id of requestIds) {
      byQuestion.set(id, family);
      if (requestInProgress(progress)) heldIds.add(id);
    }
  }
  return { families, byQuestion, heldIds };
}
