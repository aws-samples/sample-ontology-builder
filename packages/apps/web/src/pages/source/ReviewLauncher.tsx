import { ArrowUpRight } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Dialog } from '../../components/Dialog';
import { proposalsOf } from '../../lib/knowledge';
import { PendingReview } from '../project/PendingReview';
import { useDraft } from './DraftContext';
import type { Go } from './KnowledgeLists';
import type { KnowledgeScope } from './knowledge-focus';
import { ProposalWorkspace } from './ProposalWorkspace';

/** The inspector previews the queue; decisions are made where their definitions fit. */
export function ReviewLauncher({ scope, onFocus }: { scope: KnowledgeScope; onFocus: Go }) {
  const { t } = useTranslation('review');
  const { t: tp } = useTranslation('project');
  const [open, setOpen] = useState(false);
  const [pending, setPending] = useState(false);
  const draft = useDraft();
  const count = proposalsOf(scope.tables, scope.metrics, scope.snapshot.definition_pairs).length;
  return (
    <div className="review-launcher">
      <p>{t('preview', { count })}</p>
      {count > 0 && (
        <button type="button" className="button button-secondary" onClick={() => setOpen(true)}>
          <ArrowUpRight size={15} />
          {t('open')}
        </button>
      )}
      {scope.pending.length > 0 && (
        <button type="button" className="button button-secondary" onClick={() => setPending(true)}>
          {tp('panel.pendingChanges')} {scope.pending.length}
        </button>
      )}
      <Dialog
        open={open}
        onClose={() => setOpen(false)}
        title={t('title')}
        className="knowledge-review-dialog"
      >
        {open && (
          <ProposalWorkspace
            projectId={scope.snapshot.project_id}
            snapshot={scope.snapshot}
            sourceId={
              scope.tables.length < scope.snapshot.tables.length
                ? scope.tables[0]?.source_id
                : undefined
            }
            onFocus={(focus) => {
              setOpen(false);
              onFocus(focus);
            }}
          />
        )}
      </Dialog>
      <PendingReview
        projectId={scope.snapshot.project_id}
        snapshot={scope.snapshot}
        canApply={draft?.canApply ?? false}
        open={pending}
        onClose={() => setPending(false)}
      />
    </div>
  );
}
