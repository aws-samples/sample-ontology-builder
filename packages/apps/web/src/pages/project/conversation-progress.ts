import type { AgentTurn } from '../../lib/agentChat';
import { outcomeOfAnswer } from '../../lib/answer-quality';
import type { Question } from '../../lib/questions';

export type ConversationProgress = {
  /** Every question and turn in this request, including rows not fetched yet. */
  requestIds?: string[];
  answered: Question[];
  empty: Question[];
  unconfirmed: Question[];
  pending: Question[];
  running: Question[];
  failed: Question[];
  cancelled: Question[];
  unavailable: Question[];
  preparing: boolean;
};

export function requestInProgress(progress: ConversationProgress | undefined): boolean {
  return Boolean(
    progress && (progress.pending.length || progress.running.length || progress.preparing),
  );
}

type Node = {
  id: string;
  key: string;
  question?: Question;
  turn?: AgentTurn;
  order: number;
  owners: Set<string>;
  children: Set<string>;
  previous: Set<string>;
  following: Set<string>;
};
type Protected = 'unavailable' | 'cancelled';

/** A protected row conveys only its identity and generic state, never cached prose. */
function protectedRow(question: Question, state: Protected): Question {
  return {
    id: question.id,
    conversation_id: question.conversation_id,
    question: '',
    asked_at: question.asked_at,
    finished_at: question.finished_at,
    status: state === 'cancelled' ? 'cancelled' : 'failed',
    answer: null,
    error: '',
    term_answer: null,
    knowledge_added: null,
    ...(state === 'cancelled' ? { cancel_requested: true } : { withheld: 'access.unavailable' }),
  };
}

export type ConversationProgressIndex = {
  read: (anchor?: Pick<Question, 'id' | 'conversation_id'>) => ConversationProgress | undefined;
  familyKey: (anchor: Pick<Question, 'id' | 'conversation_id'>) => string | undefined;
};

type Family = {
  key: string;
  first: string;
  ids: string[];
  records: Node[];
  resolved: boolean;
  progress?: ConversationProgress;
};

/** Build once per immutable question/turn snapshot; no data survives in a global cache. */
export function createConversationProgressIndex(
  questions: Question[],
  turns: AgentTurn[],
): ConversationProgressIndex {
  const nodes = new Map<string, Node>();
  const node = (id: string, conversation: string) => {
    const key = `${conversation}\0${id}`;
    let found = nodes.get(key);
    if (!found) {
      found = {
        id,
        key,
        order: nodes.size,
        owners: new Set(),
        children: new Set(),
        previous: new Set(),
        following: new Set(),
      };
      nodes.set(key, found);
    }
    return found;
  };
  for (const question of questions) node(question.id, question.conversation_id).question = question;
  for (const turn of turns) node(turn.id, turn.conversation_id).turn = turn;
  const own = (parent: Node, child: Node) => {
    if (parent === child) return;
    parent.children.add(child.key);
    child.owners.add(parent.key);
  };
  for (const question of questions) {
    const current = node(question.id, question.conversation_id);
    for (const owner of [question.parent_id, question.agent_turn_id])
      if (owner) own(node(owner, question.conversation_id), current);
    for (const child of question.parts ?? []) own(current, node(child, question.conversation_id));
    const previous = question.term_answer?.question_id;
    if (previous && previous !== question.id) {
      const original = node(previous, question.conversation_id);
      original.following.add(current.key);
      current.previous.add(original.key);
    }
  }
  for (const turn of turns)
    for (const child of turn.question_ids)
      own(node(turn.id, turn.conversation_id), node(child, turn.conversation_id));

  // Child completion/fetch order must not bring an older, unrelated request back.
  const records = [...nodes.values()].filter((item) => item.question || item.turn);
  const anchors = records.filter((item) => item.turn || item.owners.size === 0);
  const time = (item: Node) => {
    const value = Date.parse(item.question?.asked_at ?? item.turn?.created_at ?? '');
    return Number.isFinite(value) ? value : 0;
  };
  const latest = (anchors.length ? anchors : records).sort(
    (a, b) => time(b) - time(a) || b.order - a.order,
  )[0];
  const from = (anchor?: Pick<Question, 'id' | 'conversation_id'>) =>
    anchor ? nodes.get(`${anchor.conversation_id}\0${anchor.id}`) : latest;
  const connected = (start: Node) => {
    const family = new Set<string>();
    const visit = [start.key];
    while (visit.length) {
      const key = visit.pop()!;
      if (family.has(key)) continue;
      family.add(key);
      const current = nodes.get(key)!;
      visit.push(...current.owners, ...current.children, ...current.previous, ...current.following);
    }
    return family;
  };
  const families = new Map<string, Family>();
  const familyOf = (start: Node) => {
    const known = families.get(start.key);
    if (known) return known;
    const keys = connected(start);
    const members = [...keys].map((key) => nodes.get(key)!);
    const family: Family = {
      key: start.key,
      first: start.key,
      ids: members.map((item) => item.id),
      records: members
        .filter((item) => item.question || item.turn)
        .sort((a, b) => a.order - b.order),
      resolved: false,
    };
    for (const key of keys) families.set(key, family);
    return family;
  };
  const cancelled = (entry: Node) =>
    Boolean(
      entry.question?.cancel_requested ||
      entry.turn?.cancel_requested ||
      entry.question?.status === 'cancelled' ||
      entry.turn?.status === 'cancelled',
    );
  const propagate = (seed: (item: Node) => boolean, includeReplies = false) => {
    const reached = new Set<string>();
    const visit = records.filter(seed).map((item) => item.key);
    while (visit.length) {
      const key = visit.pop()!;
      if (reached.has(key)) continue;
      reached.add(key);
      const current = nodes.get(key)!;
      visit.push(...current.children);
      if (includeReplies) visit.push(...current.following);
    }
    return reached;
  };
  // These are the reverse edges of the old per-row ancestor walks, including
  // cycles and declared children whose public projection has not arrived yet.
  const unavailable = propagate(
    (item) => Boolean(item.question?.withheld || item.turn?.withheld),
    true,
  );
  const cancelledOwned = propagate(cancelled);
  const endedOwned = propagate(
    (item) =>
      cancelled(item) ||
      ['failed', 'not_answerable'].includes(item.question?.status ?? '') ||
      item.turn?.status === 'failed',
  );
  const protection = (item: Node): Protected | undefined => {
    if (unavailable.has(item.key)) return 'unavailable';
    if (cancelled(item) || (item.question?.status === 'running' && cancelledOwned.has(item.key)))
      return 'cancelled';
    return undefined;
  };
  const hasVisibleChildren = new Map<string, boolean>();
  const visibleChildren = (item: Node) => {
    const known = hasVisibleChildren.get(item.key);
    if (known !== undefined) return known;
    const seen = new Set<string>([item.key]);
    const todo = [...item.children];
    while (todo.length) {
      const key = todo.pop()!;
      if (seen.has(key)) continue;
      seen.add(key);
      const child = nodes.get(key)!;
      if (child.question) {
        hasVisibleChildren.set(item.key, true);
        return true;
      }
      todo.push(...child.children);
    }
    hasVisibleChildren.set(item.key, false);
    return false;
  };
  const evaluate = (family: Family) => {
    // Declared children can arrive after a completed parent. A terminal failure or
    // cancellation ends only its own branch; successful siblings remain readable.
    const missingChildOwners = family.records.filter(
      (item) =>
        !protection(item) &&
        !endedOwned.has(item.key) &&
        [...item.children].some((key) => {
          const child = nodes.get(key)!;
          return !child.question && !child.turn;
        }),
    );
    const progress: ConversationProgress = {
      answered: [],
      empty: [],
      unconfirmed: [],
      pending: [],
      running: [],
      failed: [],
      cancelled: [],
      unavailable: [],
      preparing: false,
    };
    let activeWrapper = false;
    for (const current of family.records) {
      const question = current.question;
      const protectedState = protection(current);
      const wrapper = Boolean(current.turn) || visibleChildren(current);
      if (
        wrapper &&
        !protectedState &&
        (['queued', 'running', 'waiting'].includes(current.turn?.status ?? '') ||
          (question?.status === 'running' &&
            !['failed', 'cancelled'].includes(current.turn?.status ?? '')))
      )
        activeWrapper = true;
      if (!question || wrapper || question.status === 'split' || question.status === 'clarified')
        continue;
      // A new wrapper alone is not proof that a choice was accepted: its intake or
      // dispatch may fail. An actual continuation result supersedes the old offer.
      const superseded = [...current.following].some((key) => {
        const next = nodes.get(key)!;
        return (
          next.question && !next.turn && !['failed', 'cancelled'].includes(next.question.status)
        );
      });
      if (superseded) continue;
      if (protectedState) {
        progress[protectedState].push(protectedRow(question, protectedState));
        continue;
      }
      switch (question.status) {
        case 'answered':
          if (question.answer) progress[outcomeOfAnswer(question.answer)].push(question);
          break;
        case 'chat':
          if (question.answer) progress.answered.push(question);
          break;
        case 'needs_clarification':
          progress.pending.push(question);
          break;
        case 'running':
          progress.running.push(question);
          break;
        case 'not_answerable':
          if (question.answer?.refusal?.code === 'review.unresolved_empty')
            progress.unconfirmed.push(question);
          else progress.failed.push(question);
          break;
        case 'failed':
          progress.failed.push(question);
          break;
      }
    }
    const hasResults = [
      progress.answered,
      progress.empty,
      progress.unconfirmed,
      progress.failed,
      progress.cancelled,
      progress.unavailable,
    ].some((items) => items.length > 0);
    const awaitingChildren = missingChildOwners.some(
      (item) =>
        hasResults ||
        item.turn?.status === 'completed' ||
        ['chat', 'answered'].includes(item.question?.status ?? ''),
    );
    progress.preparing = (activeWrapper || awaitingChildren) && progress.running.length === 0;
    return progress.preparing ||
      Object.values(progress).some((value) => Array.isArray(value) && value.length)
      ? progress
      : undefined;
  };
  return {
    familyKey: (anchor) => {
      const start = from(anchor);
      return start ? familyOf(start).key : undefined;
    },
    read: (anchor) => {
      const start = from(anchor);
      if (!start) return undefined;
      const family = familyOf(start);
      if (!family.resolved) {
        family.progress = evaluate(family);
        family.resolved = true;
      }
      if (!family.progress) return undefined;
      // Preserve requestIds traversal order for the optional anchor API. The
      // family status is shared, while callers keep their original anchor order.
      const requestIds =
        family.first === start.key
          ? family.ids
          : [...connected(start)].map((key) => nodes.get(key)!.id);
      return { ...family.progress, requestIds };
    },
  };
}

/** Current work in the latest request family; a reply continues its original request. */
export function conversationProgress(
  questions: Question[],
  turns: AgentTurn[],
  anchor?: Pick<Question, 'id' | 'conversation_id'>,
): ConversationProgress | undefined {
  return createConversationProgressIndex(questions, turns).read(anchor);
}
