import { Check } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { changeSetTitle } from '../../lib/server-messages';
import { Button } from '../../components/Button';
import { describeChange, type Change, type KnowledgeSnapshot } from '../../lib/knowledge';
import { useDraft } from './DraftContext';
import { ImpactView } from './ImpactView';
import { cameFrom, waitedSince } from './pending-changes';
import { usePendingReview } from './usePendingReview';
import { WithdrawChange } from './WithdrawChange';

const NO_CHANGES: Change[] = [];

/**
 * Change sets waiting for an editor: words taught in conversations and proposals people
 * sent. They are chosen and applied together, so the knowledge moves by one version per
 * review, not one per word.
 */
export function PendingChanges({
  projectId,
  snapshot,
  origin,
  title,
}: {
  projectId: string;
  snapshot: KnowledgeSnapshot;
  /** Only the changes from here: `document:{id}`. */
  origin?: string;
  title?: string;
}) {
  const { t } = useTranslation('knowledge');
  const { t: tr } = useTranslation('review');
  const draft = useDraft();
  const review = usePendingReview(projectId, origin);
  const { pending, chosen, busy } = review;
  if (!pending.length) return null;
  return (
    <section className="pending-changes">
      <h4>
        {title ?? t('pending.title')} {pending.length}
      </h4>
      <p className="inspector-note">{t('pending.note')}</p>
      {review.changed > 0 && (
        <p className="form-error" role="status">
          {tr('selectionChanged', { count: review.changed })}
        </p>
      )}
      <ul className="item-list">
        {pending.map((change) => (
          <li key={change.id} className="item proposal">
            <div className="item-body pending-change">
              {draft?.canApply && (
                <input
                  type="checkbox"
                  aria-label={t('pending.include', { title: change.title })}
                  checked={review.isChosen(change.id)}
                  onChange={() => review.toggle(change.id)}
                />
              )}
              <div>
                <strong>{changeSetTitle(change.title)}</strong>
                <small className="pending-origin">
                  {t(cameFrom(change.origin))} · {change.author} ·{' '}
                  {waitedSince().format(new Date(change.created_at))}
                </small>
                <ul className="proposal-changes">
                  {change.changes.map((c, i) => (
                    <li key={i}>{describeChange(c, snapshot)}</li>
                  ))}
                </ul>
              </div>
              <WithdrawChange
                title={change.title}
                busy={busy}
                onConfirm={(options) => review.withdraw(change.id, options)}
                canRemember={Boolean(draft?.canApply && change.review_key)}
                changes={change.changes.map((c) => describeChange(c, snapshot))}
              />
            </div>
          </li>
        ))}
      </ul>
      {draft?.canApply && chosen.length > 0 && (
        <ImpactView
          key={review.signature}
          projectId={projectId}
          changes={NO_CHANGES}
          applies={chosen}
          onAllowed={review.setAllowed}
          onRead={review.setRead}
        />
      )}
      {draft?.canApply && (
        <div className="pending-apply">
          <Button disabled={busy || chosen.length === 0 || !review.allowed} onClick={review.apply}>
            <Check size={15} aria-hidden="true" />
            {t('pending.applyChosen', { count: chosen.length, version: snapshot.version + 1 })}
          </Button>
        </div>
      )}
      {review.error && (
        <p className="form-error" role="alert">
          {review.error}
        </p>
      )}
    </section>
  );
}
