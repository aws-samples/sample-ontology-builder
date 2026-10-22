import i18n, { locale, type Language } from '../../i18n';
import { shown, type KnowledgeSnapshot } from '../../lib/knowledge';
import type { Question } from '../../lib/questions';

// What the conversation shows means: which questions are its thread, which answer goes on
// the desk, which question may be stopped, and the questions offered to begin with.
// Reading and asking them is useQuestionLifecycle; drawing them is Conversation.

/** A few questions the active knowledge can answer, from its most asked-about metrics. */
export function examples(
  snapshot: KnowledgeSnapshot | undefined,
  language: Language = locale(),
): string[] {
  if (!snapshot) return [];
  const role = new Map(snapshot.tables.map((t) => [t.id, t.role]));
  const valid = snapshot.metrics.filter((m) => m.status === 'valid');
  const events = valid.filter((m) => role.get(m.table) === 'event' && m.time_column);
  const states = valid.filter((m) => role.get(m.table) === 'snapshot');
  const label = (metric: (typeof valid)[number]) => shown(metric, language).label || metric.name;
  return [
    ...events
      .slice(0, 1)
      .map((m) => i18n.t('project:page.exampleLastMonth', { lng: language, metric: label(m) })),
    ...events
      .slice(1, 2)
      .map((m) => i18n.t('project:page.exampleDaily', { lng: language, metric: label(m) })),
    ...states.slice(0, 1).map(label),
  ];
}

/**
 * The conversation's questions as read, and the one just sent until the reading holds
 * it. Sent in a new conversation, it stays shown while the address moves to the one made
 * (a navigation, which lands after the answer to the send).
 */
export function threadOf(
  fetched: Question[],
  sent: Question | null,
  current: string | null,
): { pending: Question | null; thread: Question[] } {
  const pending =
    sent &&
    (sent.conversation_id === (current ?? '') || sent.conversation_id === '' || !current) &&
    !fetched.some((q) => q.id === sent.id)
      ? sent
      : null;
  return { pending, thread: pending ? [...fetched, pending] : fetched };
}

/** The answer on the desk: the one just asked once answered, else the one picked, else the newest. */
export const onDeskOf = (answered: Question[], follow: string | null, picked: string | null) =>
  answered.find((q) => q.id === follow) ?? answered.find((q) => q.id === picked) ?? answered.at(-1);

/**
 * The question running now that may be stopped: once the API has named it (not while it
 * is being sent), where stopping is turned on.
 */
export const stoppableOf = (thread: Question[], stopOn: boolean | undefined) =>
  stopOn ? thread.find((q) => q.status === 'running' && !q.id.startsWith('sending-')) : undefined;
