import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { Question } from '../../lib/questions';
import type { AnswerExplorerTab } from './AnswerExplorer';
import { onDeskOf } from './question-thread';

// What the screen holds about the thread, beside the questions themselves: which answer is
// on the desk, and what a screen reader was last told.

/**
 * One answer on the desk, the panel beside the thread opened from an answer: the one just
 * asked once answered, else the one picked, else the newest. Picking one stops following
 * the one just asked.
 */
export function useAnswerDesk(answered: Question[], follow: string | null, unfollow: () => void) {
  const [picked, setPicked] = useState<string | null>(null);
  const [deskOpen, setDeskOpen] = useState(false);
  // Where it opens and how many times: each opening starts on its own tab, never the last one.
  const [desk, setDesk] = useState<{ tab: AnswerExplorerTab; opening: number; row: number | null }>(
    {
      tab: 'explore',
      opening: 0,
      row: null,
    },
  );
  const onDesk = onDeskOf(answered, follow, picked);
  const pick = (id: string) => {
    setPicked(id);
    unfollow();
  };
  const openDesk = (id: string, tab: AnswerExplorerTab = 'explore', row: number | null = null) => {
    pick(id);
    setDesk((current) => ({ tab, opening: current.opening + 1, row }));
    setDeskOpen(true);
  };
  return {
    onDesk,
    deskOpen,
    deskTab: desk.tab,
    deskOpening: desk.opening,
    deskRow: desk.row,
    closeDesk: () => setDeskOpen(false),
    pick,
    openDesk,
  };
}

/**
 * What a screen reader is told: an answer that has just come, once, not the whole thread
 * again (nor a step's seconds). Only a question seen running, or the one just asked, is
 * news when it settles; the answers of a conversation opened are not.
 */
export function useArrivalNews(
  thread: Question[],
  follow: string | null,
  boundary?: unknown,
): string {
  const { t } = useTranslation('project');
  const waiting = thread.filter((q) => q.status === 'running').map((q) => q.id);
  const waitingKey = [...waiting, follow ?? ''].join(',');
  const [told, setTold] = useState(() => ({
    boundary,
    key: '',
    waited: new Set<string>(),
    said: new Set<string>(),
    text: '',
  }));
  if (told.boundary !== boundary) {
    setTold({ boundary, key: '', waited: new Set(), said: new Set(), text: '' });
    return '';
  }
  if (told.key !== waitingKey) {
    const waited = new Set([...told.waited, ...waiting, ...(follow ? [follow] : [])]);
    setTold({ ...told, key: waitingKey, waited });
  }
  const fresh = thread.find(
    (q) => q.status !== 'running' && told.waited.has(q.id) && !told.said.has(q.id),
  );
  if (fresh) {
    setTold({
      ...told,
      said: new Set([...told.said, fresh.id]),
      text: t('page.arrived', { question: fresh.question }),
    });
  }
  return told.text;
}
