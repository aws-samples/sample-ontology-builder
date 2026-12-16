import { X } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { describeChange, type KnowledgeSnapshot } from '../../lib/knowledge';
import { ImpactView } from './ImpactView';
import { baseShown, movedOn, staleDecisions } from './knowledge-draft';
import { useDraftSend } from './useDraftSend';
import { EvaluationButton } from '../evaluation/EvaluationDialog';
import './review-draft-dialog.css';

/** The same draft review, inline beside decisions or in the graph's dialog. */
export function ReviewDraft({
  projectId,
  snapshot,
  presentation = 'inline',
}: {
  projectId: string;
  snapshot: KnowledgeSnapshot;
  presentation?: 'inline' | 'dialog';
}) {
  const { t } = useTranslation('knowledge');
  const { t: tr } = useTranslation('review');
  const [reviewing, setReviewing] = useState(false);
  const [allowedFor, setAllowedFor] = useState<string | null>(null);
  const { draft, title, setTitle, setRead, send } = useDraftSend(projectId, snapshot, {
    onSent: () => setReviewing(false),
  });
  if (!draft?.changes.length) return null;
  const signature = JSON.stringify([snapshot.version, draft.changes, draft.fingerprints]);
  const moved = movedOn(draft.base, snapshot.version);
  const stale = staleDecisions(draft, snapshot).length > 0;
  const actions = (
    <div className="edit-actions">
      {presentation === 'dialog' && (
        <Button variant="secondary" onClick={() => setReviewing(false)}>
          {t('draft.keepEditing')}
        </Button>
      )}
      <Button
        disabled={send.isPending || stale || (draft.canApply && allowedFor !== signature)}
        onClick={() => send.mutate()}
      >
        {send.isPending
          ? t('draft.saving')
          : draft.canApply
            ? t('draft.apply', { version: snapshot.version + 1 })
            : t('draft.send')}
      </Button>
    </div>
  );
  const content = (
    <div className="review-draft-details">
      {moved && (
        <p className="form-error" role="alert">
          {t('draft.moved', {
            base: baseShown(draft.base!),
            version: snapshot.version,
          })}
        </p>
      )}
      {stale && (
        <p className="form-error" role="alert">
          {tr('staleChoice')}
        </p>
      )}
      <ol className="draft-list">
        {draft.changes.map((change, index) => (
          <li key={index}>
            <span>{describeChange(change, snapshot)}</span>
            <button
              type="button"
              aria-label={t('draft.removeChange')}
              onClick={() => draft.remove(index)}
            >
              <X size={14} aria-hidden="true" />
            </button>
          </li>
        ))}
      </ol>
      {draft.canApply && (
        <ImpactView
          key={signature}
          projectId={projectId}
          changes={draft.changes}
          onAllowed={(allowed) => setAllowedFor(allowed ? signature : null)}
          onRead={setRead}
        />
      )}
      {draft.canApply && (
        <EvaluationButton
          projectId={projectId}
          snapshot={snapshot}
          canEdit
          changes={draft.changes}
        />
      )}
      <label className="field">
        <span>{t('draft.whatChanged')}</span>
        <input
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          placeholder={t('draft.whatChangedPlaceholder')}
        />
      </label>
      {send.isError && (
        <p className="form-error" role="alert">
          {send.error.message}
        </p>
      )}
      {presentation === 'inline' && actions}
    </div>
  );
  return (
    <section className="review-draft">
      <div className="draft-bar" role="status">
        <strong>
          {presentation === 'dialog'
            ? t('draft.count', { count: draft.changes.length })
            : tr('selected', { count: draft.changes.length })}
        </strong>
        {moved && (
          <span>
            {t('draft.moved', { base: baseShown(draft.base!), version: snapshot.version })}
          </span>
        )}
        <Button variant="secondary" onClick={draft.clear}>
          {t('draft.discardAll')}
        </Button>
        <Button onClick={() => setReviewing((shown) => !shown)} aria-expanded={reviewing}>
          {draft.canApply ? t('draft.reviewApply') : t('draft.reviewPropose')}
        </Button>
      </div>
      {presentation === 'dialog' ? (
        <Dialog
          open={reviewing}
          onClose={() => setReviewing(false)}
          title={draft.canApply ? t('draft.reviewTitleApply') : t('draft.reviewTitlePropose')}
          className="edit-dialog review-draft-dialog"
        >
          {content}
          {actions}
        </Dialog>
      ) : (
        reviewing && content
      )}
    </section>
  );
}
