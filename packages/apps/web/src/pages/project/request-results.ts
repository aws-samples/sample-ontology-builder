import type { AgentTurn } from '../../lib/agentChat';
import type { Question } from '../../lib/questions';
import {
  createConversationProgressIndex,
  requestInProgress,
  type ConversationProgress,
  type ConversationProgressIndex,
} from './conversation-progress';
import type { Exchange } from './agent-thread';

export type AppliedCondition = {
  term: string;
  meaning: string;
  targets: Question[];
};

export type RequestResultsPlan = {
  questions: Question[];
  resultIds: ReadonlySet<string>;
  conditionIds: ReadonlySet<string>;
  conditions: AppliedCondition[];
};

const identity = (question: Pick<Question, 'conversation_id' | 'id'>) =>
  `${question.conversation_id}\0${question.id}`;
const chronology = (left: Question, right: Question) =>
  Date.parse(left.asked_at) - Date.parse(right.asked_at) || left.id.localeCompare(right.id);

/** A continuation inherits its original branch; split children follow their saved ID order. */
export function orderRequestResults(results: Question[], questions: Question[]): Question[] {
  const byId = new Map(questions.map((question) => [identity(question), question]));
  const ordered = [...questions].sort(chronology);
  const fallback = new Map(ordered.map((question, index) => [identity(question), index]));
  const rank = (question: Question, seen = new Set<string>()): number[] => {
    const key = identity(question);
    const last = [Number.MAX_SAFE_INTEGER, fallback.get(key) ?? 0];
    if (seen.has(key)) return last;
    seen.add(key);
    const find = (id: string | undefined) =>
      id ? byId.get(`${question.conversation_id}\0${id}`) : undefined;
    const parent = find(question.parent_id);
    const index = parent?.parts?.indexOf(question.id) ?? -1;
    if (parent && index >= 0) return [...rank(parent, seen), index];
    const previous = find(question.term_answer?.question_id);
    if (previous && previous.id !== question.id) return rank(previous, seen);
    // Older projections omit parent_id. Use a unique saved ownership edge only.
    const owners = questions.filter(
      (owner) =>
        owner.conversation_id === question.conversation_id &&
        owner.id !== question.id &&
        owner.parts?.includes(question.id),
    );
    if (owners.length === 1) {
      const owner = owners[0];
      return [...rank(owner, seen), owner.parts!.indexOf(question.id)];
    }
    return last;
  };
  const ranked = results.map((question) => ({
    question,
    rank: rank(question),
  }));
  return ranked
    .sort((left, right) => {
      for (let index = 0; index < Math.max(left.rank.length, right.rank.length); index++) {
        const difference = (left.rank[index] ?? -1) - (right.rank[index] ?? -1);
        if (difference) return difference;
      }
      return chronology(left.question, right.question);
    })
    .map(({ question }) => question);
}

/**
 * An exchange with its results in the order its question asks for them, from the first that
 * comes. A split's parts are as it lists them; calculations asked for one after another, as
 * the turn made them, which the exchange's own question does not say until it has ended.
 */
export function inQuestionOrder(exchange: Exchange, questions: Question[]): Exchange {
  const { question, turn, results } = exchange;
  if (results.length < 2) return exchange;
  const asked = turn?.question_ids.length ? { ...question, parts: turn.question_ids } : question;
  return {
    ...exchange,
    results: orderRequestResults(
      results,
      questions.map((item) => (item.id === question.id ? asked : item)),
    ),
  };
}

/** Move complete, readable data cards only; choices, failures and protected rows stay in place. */
export function requestResults(
  questions: Question[],
  turns: AgentTurn[],
  progress: ConversationProgress | undefined,
  working = false,
): RequestResultsPlan | undefined {
  if (!progress?.requestIds?.length || working || requestInProgress(progress)) return undefined;
  const wanted = new Set(progress.requestIds);
  const current = questions.filter((question) => wanted.has(question.id));
  const byId = new Map(current.map((question) => [identity(question), question]));
  const byTurn = new Map(turns.map((turn) => [`${turn.conversation_id}\0${turn.id}`, turn]));
  const readable = (question: Question): boolean => {
    if (question.cancel_requested || question.status === 'cancelled') return false;
    const visit = [question];
    const seen = new Set<string>();
    while (visit.length) {
      const entry = visit.pop()!;
      const key = identity(entry);
      if (seen.has(key)) continue;
      seen.add(key);
      if (entry.withheld || byTurn.get(key)?.withheld) return false;
      for (const id of [entry.parent_id, entry.agent_turn_id, entry.term_answer?.question_id]) {
        if (!id) continue;
        const ownerKey = `${entry.conversation_id}\0${id}`;
        if (byTurn.get(ownerKey)?.withheld) return false;
        const owner = byId.get(ownerKey);
        if (owner) visit.push(owner);
      }
      // Legacy ownership may be declared only on the wrapper's parts array.
      for (const owner of current)
        if (
          owner.conversation_id === entry.conversation_id &&
          owner.id !== entry.id &&
          owner.parts?.includes(entry.id)
        )
          visit.push(owner);
    }
    return true;
  };
  const terminal = new Set(
    [...progress.answered, ...progress.empty, ...progress.unconfirmed].map(identity),
  );
  const candidates = current.filter(
    (question) =>
      terminal.has(identity(question)) &&
      !byTurn.has(identity(question)) &&
      ['answered', 'not_answerable'].includes(question.status) &&
      readable(question),
  );
  if (candidates.length < 2) return undefined;
  const conditions = new Map<string, AppliedCondition>();
  const conditionIds = new Set<string>();
  for (const target of candidates) {
    const visit = [target];
    const seen = new Set<string>();
    while (visit.length) {
      const question = visit.pop()!;
      const key = identity(question);
      if (seen.has(key)) continue;
      seen.add(key);
      if (!readable(question)) continue;
      if (question.answer && question.applied_answer) {
        const { term, meaning } = question.applied_answer;
        const conditionKey = JSON.stringify([term, meaning]);
        const condition = conditions.get(conditionKey) ?? { term, meaning, targets: [] };
        if (!condition.targets.some((item) => identity(item) === identity(target)))
          condition.targets.push(target);
        conditions.set(conditionKey, condition);
        conditionIds.add(question.id);
      }
      // Follow the data branch before its batch wrapper. A wrapper's reply_to can
      // name a sibling and must not assign that sibling's conditions to this result.
      const originId = question.parent_id || question.term_answer?.question_id;
      if (originId) {
        const origin = byId.get(`${question.conversation_id}\0${originId}`);
        if (origin) visit.push(origin);
      } else if (question.agent_turn_id) {
        const owner = byId.get(`${question.conversation_id}\0${question.agent_turn_id}`);
        if (owner) visit.push(owner);
      }
    }
  }
  return {
    questions: orderRequestResults(candidates, current),
    resultIds: new Set(candidates.map((question) => question.id)),
    conditionIds,
    conditions: [...conditions.values()],
  };
}

export type RequestResultsGroup = {
  id: string;
  afterId: string;
  plan: RequestResultsPlan;
};

/** A later independent question does not move or ungroup completed request results. */
export function requestResultGroups(
  questions: Question[],
  turns: AgentTurn[],
  exchanges: Exchange[],
  active: ConversationProgress | undefined,
  working = false,
  index: ConversationProgressIndex = createConversationProgressIndex(questions, turns),
): RequestResultsGroup[] {
  const questionFamilies = new Map<string, Question[]>();
  const turnFamilies = new Map<string, AgentTurn[]>();
  const exchangeFamilies = new Map<string, Exchange[]>();
  for (const question of questions) {
    const key = index.familyKey(question);
    if (!key) continue;
    const family = questionFamilies.get(key) ?? [];
    family.push(question);
    questionFamilies.set(key, family);
  }
  for (const turn of turns) {
    const key = index.familyKey(turn);
    if (!key) continue;
    const family = turnFamilies.get(key) ?? [];
    family.push(turn);
    turnFamilies.set(key, family);
  }
  for (const exchange of exchanges) {
    const key = index.familyKey(exchange.question);
    if (!key) continue;
    const family = exchangeFamilies.get(key) ?? [];
    family.push(exchange);
    exchangeFamilies.set(key, family);
  }
  const groups: RequestResultsGroup[] = [];
  for (const [key, members] of exchangeFamilies) {
    const progress = index.read(members[0].question);
    if (!progress?.requestIds?.length) continue;
    const family = new Set(progress.requestIds);
    const activeFamily = active?.requestIds?.some((id) => family.has(id));
    const plan = requestResults(
      questionFamilies.get(key) ?? [],
      turnFamilies.get(key) ?? [],
      progress,
      working && activeFamily,
    );
    if (!plan) continue;
    groups.push({
      id: members[0].question.id,
      afterId: members[members.length - 1].question.id,
      plan,
    });
  }
  return groups;
}
