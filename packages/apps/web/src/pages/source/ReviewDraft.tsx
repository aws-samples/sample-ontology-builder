import { X } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { describeChange, type KnowledgeSnapshot } from '../../lib/knowledge';
import { ImpactView } from './ImpactView';
import { useDraftSend } from './useDraftSend';
import { EvaluationButton } from '../evaluation/EvaluationDialog';

/** Review the selected batch in place, without opening a second review dialog. */
export function ReviewDraft({
  projectId,
  snapshot,
}: {
  projectId: string;
  snapshot: KnowledgeSnapshot;
}) {
  const { t } = useTranslation('knowledge');
  const { t: tr } = useTranslation('review');
  const [reviewing, setReviewing] = useState(false);
  const [allowed, setAllowed] = useState(false);
  const { draft, title, setTitle, setRead, send } = useDraftSend(projectId, snapshot, {
    onSent: () => setReviewing(false),
  });
  if (!draft?.changes.length) return null;
  return (
    <section className="review-draft">
      <div className="draft-bar" role="status">
        <strong>{tr('selected', { count: draft.changes.length })}</strong>
        <Button variant="secondary" onClick={draft.clear}>
          {t('draft.discardAll')}
        </Button>
        <Button onClick={() => setReviewing((shown) => !shown)} aria-expanded={reviewing}>
          {draft.canApply ? t('draft.reviewApply') : t('draft.reviewPropose')}
        </Button>
      </div>
      {reviewing && (
        <div className="review-draft-details">
          <ol className="draft-list">
            {draft.changes.map((change, index) => (
              <li key={index}>
                <span>{describeChange(change, snapshot)}</span>
                <button
                  type="button"
                  aria-label={t('draft.removeChange')}
                  onClick={() => draft.remove(index)}
                >
                  <X size={14} />
                </button>
              </li>
            ))}
          </ol>
          {draft.canApply && (
            <ImpactView
              key={JSON.stringify(draft.changes)}
              projectId={projectId}
              changes={draft.changes}
              onAllowed={setAllowed}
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
      )}
    </section>
  );
}
