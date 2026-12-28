import i18n from '../../i18n';
import type { AgentTurn } from '../../lib/agentChat';
import { sayNote, type Note } from '../../lib/notes';
import type { Question } from '../../lib/questions';
import { sayRefusal, type HostRefusal } from '../../lib/refusals';
import { serverMessage } from '../../lib/server-messages';

/** What of its results a completed reply says again word for word, if it does. */
export type RepeatedNotice = { hostNote?: Note; hostRefusal?: HostRefusal };

/**
 * A direct reply can repeat a child engine's host notice as its final prose. The original
 * records are kept; only a whole, structured notice is said in the reader's language.
 */
export function repeatedNotice(
  question: Question,
  turn: AgentTurn | undefined,
  results: Question[],
): RepeatedNotice {
  const message = question.answer?.message;
  if (!message || question.status !== 'chat' || (turn && turn.status !== 'completed')) return {};
  const open = results.filter((result) => !result.withheld && !result.cancel_requested);
  const hostNote = open
    .flatMap((result) => result.answer?.notes ?? [])
    .find(
      (note) => note.code !== 'text' && !note.code.startsWith('text.') && note.text === message,
    );
  const refused = open.find(
    (result) =>
      result.answer?.refusal && (result.answer.message === message || result.error === message),
  );
  const refusal = refused?.answer?.refusal;
  return { hostNote, hostRefusal: refusal ? { ...refusal, text: message } : undefined };
}

/** A completed reply that is exactly one of the host's own notices, in the reader's language. */
export function hostReply(
  question: Question,
  turn: AgentTurn | undefined,
  { hostNote, hostRefusal }: RepeatedNotice,
): string | undefined {
  const message = question.answer?.message ?? '';
  if (
    question.status !== 'chat' ||
    question.withheld ||
    question.cancel_requested ||
    (turn &&
      (turn.status !== 'completed' ||
        turn.withheld ||
        turn.cancel_requested ||
        turn.published_sections?.length))
  )
    return undefined;
  if (hostNote?.text === message) return sayNote(i18n.getFixedT(null, 'notes'), hostNote);
  return (
    (hostRefusal?.text === message
      ? sayRefusal(i18n.getFixedT(null, 'refusals'), hostRefusal)
      : undefined) ?? serverMessage(message)
  );
}
