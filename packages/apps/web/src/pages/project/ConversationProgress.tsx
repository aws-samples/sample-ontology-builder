import { Check, HelpCircle, Info, ArrowUpRight } from 'lucide-react';
import { useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { requestInProgress, type ConversationProgress as Progress } from './conversation-progress';
import './conversation-progress.css';

/** A saved request's results and open choices, independent of its agent's completion. */
export function ConversationProgress({
  progress,
  onViewAnswer,
  canChoose = true,
  showingResults = false,
}: {
  progress: Progress | undefined;
  onViewAnswer: (id: string) => void;
  canChoose?: boolean;
  showingResults?: boolean;
}) {
  const { t } = useTranslation('project');
  const container = useRef<HTMLElement>(null);
  if (!progress) return null;
  const { answered, empty, unconfirmed, pending, running, failed, cancelled, unavailable } =
    progress;
  const results = [...unconfirmed, ...answered, ...empty];
  const total =
    results.length +
    pending.length +
    running.length +
    failed.length +
    cancelled.length +
    unavailable.length;
  // A single question's work is already shown in its answer. This summary is for
  // real choices, multiple result items, or a result that still needs review.
  if (total < 2 && !pending.length && !unconfirmed.length) return null;
  const working = requestInProgress(progress);
  const choosing = pending.length > 0 && canChoose;
  const viewing = results.length > 0 && !working;
  const title = choosing
    ? 'waiting'
    : working
      ? 'working'
      : unconfirmed.length
        ? 'needsReview'
        : failed.length || cancelled.length || unavailable.length
          ? 'settled'
          : 'complete';
  const finished = results.length + failed.length + cancelled.length + unavailable.length;
  const counts = working
    ? [
        finished > 0 ? t('progress.finished', { count: finished }) : undefined,
        pending.length > 0
          ? t(canChoose ? 'progress.pending' : 'progress.pendingAfterWork', {
              count: pending.length,
            })
          : undefined,
        running.length > 0 ? t('progress.running', { count: running.length }) : undefined,
      ].filter(Boolean)
    : (
        [
          'answered',
          'empty',
          'unconfirmed',
          'pending',
          'running',
          'failed',
          'cancelled',
          'unavailable',
        ] as const
      )
        .filter((kind) => progress[kind].length > 0)
        .map((kind) => t(`progress.${kind}`, { count: progress[kind].length }));
  const locate = (ids: string[]) => {
    const wanted = new Set(ids);
    const thread = container.current?.closest('.question-main');
    const found = [...(thread?.querySelectorAll<HTMLElement>('[data-question-id]') ?? [])].filter(
      (element) => wanted.has(element.dataset.questionId ?? ''),
    );
    // A question back is answered under its request, not in the place its answer will have.
    const target = found.find((element) => element.closest('.conversation-choices')) ?? found[0];
    const scroller = target?.closest<HTMLElement>('.question-thread');
    if (!target || !scroller) return false;
    const tab = target.closest<HTMLButtonElement>('button[role="tab"]');
    tab?.click();
    const destination = tab?.closest<HTMLElement>('.clarification-group') ?? target;
    const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    // Move only the conversation. scrollIntoView also moves the page on small
    // screens, putting the form under the fixed header and shifting the composer.
    const inset = parseFloat(getComputedStyle(scroller).scrollPaddingTop) || 0;
    scroller.scrollTo({
      top: Math.max(
        0,
        scroller.scrollTop +
          destination.getBoundingClientRect().top -
          scroller.getBoundingClientRect().top -
          inset,
      ),
      behavior: reduce ? 'instant' : 'smooth',
    });
    const focus = tab ?? destination;
    if (!tab) focus.tabIndex = -1;
    focus.focus({ preventScroll: true });
    return true;
  };
  return (
    <aside className="conversation-progress" aria-label={t('progress.label')} ref={container}>
      <div className="conversation-progress-copy" role="status" aria-atomic="true">
        {choosing ? (
          <HelpCircle size={17} aria-hidden="true" />
        ) : working ? (
          <span className="conversation-progress-dot" aria-hidden="true" />
        ) : unconfirmed.length || failed.length || cancelled.length || unavailable.length ? (
          <Info size={17} aria-hidden="true" />
        ) : (
          <Check size={17} aria-hidden="true" />
        )}
        <div>
          <strong>{t(`progress.${title}`)}</strong>
          <p>{counts.join(' · ')}</p>
          {working && total > 1 && (
            <p className="conversation-progress-results-note">
              {t(showingResults ? 'progress.resultsArriving' : 'progress.resultsTogether')}
            </p>
          )}
        </div>
      </div>
      {(viewing || choosing) && (
        <div className="conversation-progress-actions">
          {viewing && (
            <button
              type="button"
              onClick={() => {
                if (!locate([results[0].id])) onViewAnswer(results[0].id);
              }}
            >
              {t('progress.viewAnswers')}
            </button>
          )}
          {choosing && (
            <button
              type="button"
              className="conversation-progress-choose"
              onClick={() => locate(pending.map((question) => question.id))}
            >
              {t('progress.choose')}
              <ArrowUpRight size={14} aria-hidden="true" />
            </button>
          )}
        </div>
      )}
    </aside>
  );
}
