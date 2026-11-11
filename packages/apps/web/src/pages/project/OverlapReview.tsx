import {
  AlertTriangle,
  Check,
  FileText,
  GitPullRequest,
  MessageSquare,
  Sparkles,
} from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { useState } from 'react';
import { Dialog } from '../../components/Dialog';
import {
  describeChange,
  overlapGroups,
  overlapSubject,
  type ChangeSet,
  type KnowledgeSnapshot,
} from '../../lib/knowledge';
import { waitedSince } from '../source/pending-changes';
import { usePendingReview } from '../source/usePendingReview';
import { useSteward } from './StewardDock';
import './review.css';

const ORIGIN = { conversation: MessageSquare, document: FileText, proposal: GitPullRequest };

const originOf = (set: ChangeSet) =>
  set.origin?.startsWith('conversation:')
    ? 'conversation'
    : set.origin?.startsWith('document:') || set.origin?.startsWith('collection:')
      ? 'document'
      : 'proposal';

/**
 * Waiting change sets that say something about the same thing, gathered by that thing:
 * what each says of it, side by side from the thing, and whether they say the same or
 * not. A set can be withdrawn from here (what else it changes is said first); when they
 * should become one, Knoria AI can be asked to gather them.
 */
export function OverlapReview({
  projectId,
  snapshot,
  open,
  onClose,
}: {
  projectId: string;
  snapshot: KnowledgeSnapshot | undefined;
  open: boolean;
  onClose: () => void;
}) {
  const { t } = useTranslation('project');
  return (
    <Dialog open={open} title={t('panel.repeated')} onClose={onClose} className="review-dialog">
      {open && snapshot && <OverlapReviewContent projectId={projectId} snapshot={snapshot} />}
    </Dialog>
  );
}

export function OverlapReviewContent({
  projectId,
  snapshot,
}: {
  projectId: string;
  snapshot: KnowledgeSnapshot;
}) {
  const { t } = useTranslation('project');
  const { t: tk } = useTranslation('knowledge');
  const openSteward = useSteward();
  const review = usePendingReview(projectId);
  const [withdrawing, setWithdrawing] = useState<ChangeSet | null>(null);
  const groups = overlapGroups(review.pending);
  const sets = new Set(groups.flatMap((g) => g.entries.map((e) => e.set.id)));

  if (review.loading) return <p className="field-hint">{t('loading', { ns: 'common' })}</p>;
  if (!groups.length) return <p className="overlap-body field-hint">{t('overlap.none')}</p>;
  return (
    <div className="overlap-body">
      <header className="overlap-head">
        <p>{t('overlap.summary', { places: groups.length, sets: sets.size })}</p>
        <button
          type="button"
          className="glass overlap-ask"
          onClick={() => openSteward({ seed: t('panel.repeatedSeed') })}
        >
          <Sparkles size={14} aria-hidden="true" />
          {t('overlap.ask')}
        </button>
      </header>
      <ol className="overlap-groups">
        {groups.map((group, index) => (
          <li
            key={group.key}
            className="overlap-group"
            data-same={group.same || undefined}
            style={{ ['--i' as string]: index }}
          >
            <h3>
              <span className="overlap-subject">{overlapSubject(group.key, snapshot)}</span>
              <span className="overlap-state">
                {group.same ? (
                  <Check size={13} aria-hidden="true" />
                ) : (
                  <AlertTriangle size={13} aria-hidden="true" />
                )}
                {t(group.same ? 'overlap.same' : 'overlap.differ', {
                  count: group.entries.length,
                })}
              </span>
            </h3>
            {/* From the thing, a strand to each set that speaks of it. */}
            <ul className="overlap-says">
              {group.entries.map(({ set, change }, i) => {
                const origin = originOf(set);
                const Icon = ORIGIN[origin];
                const more = set.changes.length - 1;
                return (
                  <li key={`${set.id}:${i}`}>
                    <span className="review-origin" data-origin={origin} aria-hidden="true">
                      <Icon size={14} />
                    </span>
                    <span className="overlap-said">
                      <strong>{describeChange(change, snapshot)}</strong>
                      <small>
                        {set.title} · {t(`review.origin.${origin}`)} · {set.author} ·{' '}
                        {waitedSince().format(new Date(set.created_at))}
                      </small>
                      {more > 0 && (
                        <small className="overlap-more">{t('overlap.more', { count: more })}</small>
                      )}
                    </span>
                    <button
                      type="button"
                      className="draft-button reject"
                      disabled={review.busy}
                      aria-label={t('overlap.withdraw', { title: set.title })}
                      onClick={() => (more > 0 ? setWithdrawing(set) : review.withdraw(set.id))}
                    >
                      {tk('pending.withdraw')}
                    </button>
                  </li>
                );
              })}
            </ul>
          </li>
        ))}
      </ol>
      <Dialog
        open={withdrawing !== null}
        title={t('overlap.withdrawSet')}
        onClose={() => setWithdrawing(null)}
      >
        {withdrawing && (
          <>
            <p>{t('overlap.withdrawScope', { count: withdrawing.changes.length })}</p>
            <ul>
              {withdrawing.changes.map((change, index) => (
                <li key={index}>{describeChange(change, snapshot)}</li>
              ))}
            </ul>
            <button
              type="button"
              className="draft-button reject"
              disabled={
                review.busy ||
                !review.pending.some(
                  (set) =>
                    set.id === withdrawing.id &&
                    JSON.stringify(set) === JSON.stringify(withdrawing),
                )
              }
              onClick={() => {
                review.withdraw(withdrawing.id);
                setWithdrawing(null);
              }}
            >
              {t('overlap.withdrawSet')}
            </button>
          </>
        )}
      </Dialog>
      {review.error && (
        <p className="form-error" role="alert">
          {review.error}
        </p>
      )}
    </div>
  );
}
