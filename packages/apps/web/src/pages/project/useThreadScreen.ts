import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { Question } from '../../lib/questions';
import type { AnswerExplorerTab } from './AnswerExplorer';
import { onDeskOf } from './question-thread';

// What the screen holds about the thread, beside the questions themselves: which answer is
// on the desk, and what a screen reader was last told.

/** What of an answer's results the desk shows: one of them, or what of each is to be checked. */
export type ResultsView = 'result' | 'checks';

type Desk = {
  open: boolean;
  /** Where it opens and how many times: each opening starts on its own tab, never the last one. */
  tab: AnswerExplorerTab;
  opening: number;
  row: number | null;
  /** The question whose answer's results it reads one at a time; null, it holds one answer. */
  owner: string | null;
  view: ResultsView;
  /** The result whose checks were asked for. */
  from?: string;
};

/**
 * What is on the desk, the panel beside the thread opened from an answer.
 *
 * One answer: the one just asked once answered, else the one picked, else the newest. Picking
 * one stops following the one just asked. Opened on one that may no longer be read, it is
 * put away: no other takes its place there.
 *
 * Or the results of one answer, read one at a time and only ever that answer's (`resultsOf`).
 * One withdrawn leaves the list at once and is not replaced by itself; with the last of them
 * the desk is put away. Opened again, it is on the one last read.
 */
export function useAnswerDesk({
  answered,
  follow,
  unfollow,
  resultsOf,
}: {
  answered: Question[];
  follow: string | null;
  unfollow: () => void;
  resultsOf: (owner: string) => Question[];
}) {
  const [picked, setPicked] = useState<string | null>(null);
  const [desk, setDesk] = useState<Desk>({
    open: false,
    tab: 'explore',
    opening: 0,
    row: null,
    owner: null,
    view: 'result',
  });
  const [lastRead, setLastRead] = useState<ReadonlyMap<string, string>>(new Map());
  const results = desk.open && desk.owner !== null ? resultsOf(desk.owner) : null;
  const single =
    desk.open && picked && !answered.some(({ id }) => id === follow || id === picked)
      ? undefined
      : onDeskOf(answered, follow, picked);
  if (desk.open && (results ? !results.length : !single)) setDesk({ ...desk, open: false });
  const pick = (id: string) => {
    setPicked(id);
    unfollow();
  };
  const open = ({
    tab = 'explore',
    row = null,
    owner = null,
    view = 'result',
    from,
  }: Partial<Desk>) =>
    setDesk(({ opening }) => ({ tab, row, owner, view, from, open: true, opening: opening + 1 }));
  const read = (owner: string, id: string) =>
    setLastRead((current) => new Map(current).set(owner, id));
  return {
    /** The one answer it holds, and the one marked in the thread while it is closed. */
    onDesk: results ? undefined : single,
    /** The results it reads one at a time, and which of them is open. */
    results: results ?? undefined,
    current: results && desk.owner ? lastRead.get(desk.owner) : undefined,
    desk,
    closeDesk: () => setDesk((current) => ({ ...current, open: false })),
    openDesk: (id: string, tab: AnswerExplorerTab = 'explore', row: number | null = null) => {
      pick(id);
      open({ tab, row });
    },
    openResults: (
      owner: string,
      {
        id,
        ...how
      }: { id?: string; tab?: AnswerExplorerTab; row?: number; view?: ResultsView } = {},
    ) => {
      const found = resultsOf(owner);
      const first = found.find((q) => q.id === (id ?? lastRead.get(owner))) ?? found[0];
      if (!first) return;
      read(owner, first.id);
      unfollow();
      open({ ...how, owner, from: how.view === 'checks' ? id : undefined });
    },
    showResult: (id: string) => {
      if (desk.owner === null) return;
      read(desk.owner, id);
      setDesk((current) => ({ ...current, view: 'result' }));
    },
    showChecks: () => setDesk((current) => ({ ...current, view: 'checks' })),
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
