import { locale } from '../../i18n';
import type { ChangeSet } from '../../lib/knowledge';

// What a review of the change sets waiting for an editor means: which are chosen, where
// each came from, and when it began to wait. Talking to the API is usePendingReview.

/** When a change set began to wait: the day and the time, in the reader's language. */
export const waitedSince = () =>
  new Intl.DateTimeFormat(locale(), {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });

/** Where a change set came from, as the key of its words: a conversation, a document, or a proposal. */
export const cameFrom = (origin: string | undefined) =>
  origin?.startsWith('conversation:')
    ? ('pending.fromConversation' as const)
    : origin?.startsWith('document:') || origin?.startsWith('collection:')
      ? ('pending.fromDocument' as const)
      : ('pending.proposal' as const);

/** Only explicitly chosen sets still waiting. New arrivals remain unselected. */
export const chosenOf = (pending: ChangeSet[], chosen: ReadonlySet<string>) =>
  pending.filter((c) => chosen.has(c.id)).map((c) => c.id);

/** Toggle one explicit choice without including newly arrived change sets. */
export function toggled(left: ReadonlySet<string>, id: string): Set<string> {
  const next = new Set(left);
  if (next.has(id)) next.delete(id);
  else next.add(id);
  return next;
}
