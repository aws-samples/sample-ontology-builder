import { useTranslation } from 'react-i18next';
import { Dialog } from '../../components/Dialog';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { DraftProvider } from '../source/DraftContext';
import type { View } from '../source/knowledge-focus';
import { ProposalWorkspace } from '../source/ProposalWorkspace';

export function ProposalReview({
  projectId,
  snapshot,
  canApply,
  open,
  onClose,
  onOpenKnowledge,
  sourceId,
  initialDecision,
}: {
  projectId: string;
  snapshot: KnowledgeSnapshot | undefined;
  canApply: boolean;
  open: boolean;
  onClose: () => void;
  onOpenKnowledge: (at: View) => void;
  sourceId?: string;
  initialDecision?: string;
}) {
  const { t } = useTranslation('project');
  return (
    <Dialog
      open={open}
      title={t('panel.changedMetrics')}
      onClose={onClose}
      className="knowledge-review-dialog"
    >
      {open && snapshot && (
        <DraftProvider projectId={projectId} canApply={canApply}>
          <ProposalWorkspace
            projectId={projectId}
            snapshot={snapshot}
            sourceId={sourceId}
            initialDecision={initialDecision}
            onFocus={(focus) => {
              onClose();
              onOpenKnowledge({ focus, drill: null });
            }}
          />
        </DraftProvider>
      )}
    </Dialog>
  );
}
