import { useTranslation } from 'react-i18next';
import { Dialog } from '../../components/Dialog';
import type { KnowledgeSnapshot, Proposal } from '../../lib/knowledge';
import { DraftProvider } from '../source/DraftContext';
import type { View } from '../source/knowledge-focus';
import { ProposalWorkspace } from '../source/ProposalWorkspace';

export const PROPOSAL_KINDS: Proposal['kind'][] = [
  'metric',
  'exclusion',
  'no_value',
  'exclusion_scope',
  'definition_pair',
];

export function ProposalReview({
  projectId,
  snapshot,
  canApply,
  open,
  onClose,
  onOpenKnowledge,
  sourceId,
}: {
  projectId: string;
  snapshot: KnowledgeSnapshot | undefined;
  canApply: boolean;
  open: boolean;
  onClose: () => void;
  onOpenKnowledge: (at: View) => void;
  sourceId?: string;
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
