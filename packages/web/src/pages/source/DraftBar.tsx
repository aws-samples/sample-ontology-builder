import { X } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { describeChange, type KnowledgeSnapshot } from '../../lib/knowledge';
import { Field } from './edit-parts';
import { ImpactView } from './ImpactView';
import { baseShown, movedOn } from './knowledge-draft';
import { useDraftSend } from './useDraftSend';

/** The bar under the knowledge map while a draft holds changes; review, then apply. */
export function DraftBar({
  projectId,
  snapshot,
}: {
  projectId: string;
  snapshot: KnowledgeSnapshot;
}) {
  const { t } = useTranslation('knowledge');
  const [reviewing, setReviewing] = useState(false);
  // Applying waits for what the change would do: safe, or the person said it is meant.
  const [allowed, setAllowed] = useState(false);
  const { draft, title, setTitle, setRead, send } = useDraftSend(projectId, snapshot, {
    onSent: () => setReviewing(false),
  });
  const moved = movedOn(draft?.base, snapshot.version);
  if (!draft || draft.changes.length === 0) return null;
  return (
    <>
      <div className="draft-bar" role="status">
        <strong>{t('draft.count', { count: draft.changes.length })}</strong>
        <span>
          {moved
            ? t('draft.moved', {
                base: baseShown(draft.base!),
                version: snapshot.version,
              })
            : t('draft.notApplied')}
        </span>
        <Button variant="secondary" onClick={draft.clear}>
          {t('draft.discardAll')}
        </Button>
        <Button onClick={() => setReviewing(true)}>
          {draft.canApply ? t('draft.reviewApply') : t('draft.reviewPropose')}
        </Button>
      </div>
      <Dialog
        open={reviewing}
        title={draft.canApply ? t('draft.reviewTitleApply') : t('draft.reviewTitlePropose')}
        onClose={() => setReviewing(false)}
        className="edit-dialog"
      >
        <div className="edit-form">
          <p className="edit-note">
            {draft.canApply
              ? t('draft.applyNote', { version: snapshot.version + 1 })
              : t('draft.proposeNote')}
          </p>
          {moved && (
            <p className="form-error" role="alert">
              {t('draft.moved', {
                base: baseShown(draft.base!),
                version: snapshot.version,
              })}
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
          {draft.canApply && reviewing && (
            <ImpactView
              projectId={projectId}
              changes={draft.changes}
              onAllowed={setAllowed}
              onRead={setRead}
            />
          )}
          <Field label={t('draft.whatChanged')}>
            <input
              placeholder={t('draft.whatChangedPlaceholder')}
              value={title}
              onChange={(e) => setTitle(e.target.value)}
            />
          </Field>
          {send.isError && (
            <p className="form-error" role="alert">
              {send.error.message}
            </p>
          )}
          <div className="edit-actions">
            <Button variant="secondary" onClick={() => setReviewing(false)}>
              {t('draft.keepEditing')}
            </Button>
            <Button
              disabled={send.isPending || (draft.canApply && !allowed)}
              onClick={() => send.mutate()}
            >
              {send.isPending
                ? t('draft.saving')
                : draft.canApply
                  ? t('draft.apply', { version: snapshot.version + 1 })
                  : t('draft.send')}
            </Button>
          </div>
        </div>
      </Dialog>
    </>
  );
}
