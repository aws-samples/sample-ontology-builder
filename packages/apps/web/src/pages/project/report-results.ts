import type { AgentTurn } from '../../lib/agentChat';
import type { LiveTurn } from '../../lib/agentProgress';
import { answerColumns } from '../../lib/answer-columns';
import { outcomeOfAnswer } from '../../lib/answer-quality';
import type { Question } from '../../lib/questions';
import type { Exchange } from './agent-thread';
import { hasAnswerDetails } from './answer-details';
import { certifiedResults } from './certified-results';
import { resultForm } from './result-form';

// What of an answer's results may be shown now, and in which order. Where and how they are
// drawn is not decided here (AgentExchange, StoredReport), nor by the panel that reads them
// one by one (Conversation): both take these.

/** Notes that change how a number is read: their result says so itself, wherever it stands. */
export const HEEDED_NOTES: ReadonlySet<string> = new Set([
  'answer.rows_counted',
  'answer.rows_uncounted',
  'answer.truncated',
  'answer.truncated_newest',
  'across.figures_unmet',
  'service.assumed',
  'join.parent_repeats',
  'membership.overlap',
  'membership.unclassified',
  'membership.subset_totals',
  'rows_in.partial',
  'rows_in.period_partial',
  'rows_in.range_partial',
  'defined.empty',
  'condition.holders',
  'window.rows_partial',
  'answer.asked_unshown',
  'document.route_conflict',
  'document.route_partial',
  'documents.evidence_partial',
]);

/** Whether the answer is made of more than one calculation, as soon as anything says so: the
 * turn's own list, a part that says of how many it is, or the results themselves. */
export function severalResults({ turn, results }: Exchange, live?: LiveTurn): boolean {
  return (
    results.length > 1 ||
    (turn?.question_ids.length ?? 0) > 1 ||
    Boolean(live?.ready.some((event) => event.turn_id === turn?.id && event.of > 1))
  );
}

/** A result shown as its own figures and rows. One that asks back, failed, came back empty,
 * was not confirmed or is not the reader's any more says so in its own notice instead. */
export function drawnResult({ status, withheld, cancel_requested, answer }: Question): boolean {
  return Boolean(
    status === 'answered' &&
    !withheld &&
    !cancel_requested &&
    answer?.status === 'answered' &&
    !answer.clarification &&
    outcomeOfAnswer(answer) === 'answered' &&
    answer.columns.length &&
    answer.rows.length &&
    answer.rows.every((row) => row.length === answer.columns.length) &&
    ['figure', 'figures', 'rows'].includes(resultForm(answer, answerColumns(answer))),
  );
}

/** The ids of an answer's results as the question orders them, whichever came first. One the
 * stream told before the conversation was read again goes where the turn lists it. */
export function resultOrder(results: Question[], turn: AgentTurn | undefined, more: Question[]) {
  const order = results.map((result) => result.id);
  const listed = turn?.question_ids ?? [];
  for (const { id } of more) {
    if (order.includes(id)) continue;
    const at = listed.indexOf(id);
    const before = listed.slice(0, Math.max(at, 0)).findLast((other) => order.includes(other));
    const after = listed.slice(at + 1).find((other) => order.includes(other));
    if (at < 0 || (!before && !after)) order.push(id);
    else order.splice(before ? order.indexOf(before) + 1 : order.indexOf(after!), 0, id);
  }
  return order;
}

/** Whether a result waits for the reader, or waited: no figures of its own, only a choice. */
export const asksBack = ({ status }: Question): boolean =>
  ['needs_clarification', 'clarified'].includes(status);

/** How far a result is that has only its place yet: being worked out, worked out another way
 * once the first way did not answer, or worked out and looked over. */
export type PlaceState = 'calculating' | 'another' | 'checking';
export function placeState({ status, step, tried }: Question): PlaceState {
  if (status !== 'running' || step === 'review' || step === 'evidence') return 'checking';
  return tried?.length ? 'another' : 'calculating';
}

/**
 * The results a reader may see of an exchange now. While the turn works, only those it has
 * certified, one by one; once it has settled (or asks for a choice) the others as well, each
 * with its own state. A withheld or cancelled turn shows none it had certified. `held`: the
 * request goes on (another choice, a continuation), so what is not certified waits with it.
 */
export function shownResults(
  { question, turn, results }: Exchange,
  live: LiveTurn | undefined,
  held = false,
): {
  /** Settled for good while the turn went on. */
  certified: Question[];
  shown: Question[];
  /** Those of them that stand in the exchange itself. */
  listed: Question[];
  /** Those of several that have only their place there so far, from when the question is taken
   * apart: each result then comes in where it was told to be, never before one being read. */
  waiting: Question[];
  /** Every result's id in the question's order, shown or not. */
  order: string[];
  settled: boolean;
  needsChoice: boolean;
  readable: boolean;
} {
  // A clarification is actionable immediately, even while sibling queries finish.
  // The completed turn can arrive just before its public Question projection.
  const needsChoice = results.some(
    (result) =>
      result.status === 'needs_clarification' &&
      !result.withheld &&
      !result.cancel_requested &&
      Boolean(result.answer?.clarification),
  );
  const settled =
    turn?.status === 'waiting' ||
    turn?.status === 'completed' ||
    (question.status !== 'running' && turn?.status !== 'running' && turn?.status !== 'queued');
  const readable =
    !question.withheld &&
    !turn?.withheld &&
    !question.cancel_requested &&
    !turn?.cancel_requested &&
    !['failed', 'cancelled'].includes(turn?.status ?? '');
  // Current stored children win over every cached result, including a new pending,
  // clarified or withheld state.
  const certified = certifiedResults(question, turn, results, live);
  const later = results.filter((result) => !certified.some((part) => part.id === result.id));
  const batchReply = (turn?.calls.filter((call) => call.name === 'reply').length ?? 0) >= 2;
  const open =
    !question.withheld && !turn?.withheld && (settled || ((needsChoice || batchReply) && readable));
  const order = resultOrder(results, turn, certified);
  const place = new Map(order.map((id, index) => [id, index]));
  const shown = (open ? [...certified, ...later] : certified).toSorted(
    (a, b) => place.get(a.id)! - place.get(b.id)!,
  );
  const listed = held ? shown.filter((q) => certified.includes(q) || asksBack(q)) : shown;
  // Told of as settled, it is here also while its own record still says that it runs.
  const there = new Set(listed.flatMap(({ id, status }) => (status === 'running' ? [] : id)));
  // One withdrawn or stopped has no place either: its own words are not said any more. What goes
  // on from a choice is put together and numbered with what came before it, once all of it is in.
  const waiting =
    !readable || results.length < 2 || (held && settled) || question.term_answer
      ? []
      : results.filter(
          (result) =>
            !there.has(result.id) &&
            !result.withheld &&
            !result.cancel_requested &&
            result.status !== 'cancelled' &&
            !asksBack(result) &&
            (result.status === 'running' || !settled),
        );
  return {
    certified,
    shown,
    listed,
    waiting,
    order,
    settled,
    needsChoice,
    readable,
  };
}

/** Those of one answer whose details are read side by side: its own, checked, in its order. */
export const detailedResults = (shown: Question[]): Question[] =>
  shown.filter(
    (question) => hasAnswerDetails(question) && outcomeOfAnswer(question.answer!) !== 'unconfirmed',
  );

// What a turn does once its results are in: reads them over, writes, checks what it wrote.
const WORDS = new Set(['reviewing_results', 'composing', 'checking_answer', 'coverage_repair']);

/**
 * What of an answer is still to come, as far as the turn has said so: other results, its
 * words, or something it has not named. null once nothing is.
 */
export function stillToCome(
  { question, turn, results }: Exchange,
  live: LiveTurn | undefined,
  shown: Question[],
): 'more' | 'writing' | 'checking' | null {
  const ended = ['failed', 'cancelled'];
  if (
    turn?.cancel_requested ||
    question.cancel_requested ||
    ended.includes(turn?.status ?? '') ||
    turn?.status === 'waiting' ||
    question.status !== 'running'
  )
    return results.some(({ status }) => status === 'running') ? 'more' : null;
  const here = new Set(shown.map(({ id }) => id));
  const parts = new Map<string, { of: number; ready: number }>();
  for (const { turn_id, call_id, of } of live?.ready ?? []) {
    if (turn_id !== turn?.id) continue;
    const call = parts.get(call_id) ?? { of, ready: 0 };
    parts.set(call_id, { of: Math.max(of, call.of), ready: call.ready + 1 });
  }
  if (
    results.some(({ id, status }) => status === 'running' && !here.has(id)) ||
    [...parts.values()].some(({ of, ready }) => ready < of) ||
    turn?.current_plans?.length
  )
    return 'more';
  const told = turn?.progress_detail ?? live?.progress;
  const step = told?.history.at(-1)?.step ?? told?.step ?? turn?.progress?.at(-1)?.step ?? '';
  return turn?.status === 'completed' || WORDS.has(step) ? 'writing' : 'checking';
}
