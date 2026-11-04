import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { knowledgeApi } from '../../lib/knowledge';
import { keys } from '../../lib/query-keys';
import { CandidateReviewLink } from '../source/CandidateReview';

/** A candidate is visible here, but only the active knowledge answers questions. */
export function PendingKnowledge({ projectId, enabled }: { projectId: string; enabled: boolean }) {
  const { t } = useTranslation('project');
  const versions = useQuery({
    queryKey: keys.knowledge.versions(projectId),
    queryFn: () => knowledgeApi.versions(projectId),
    enabled,
  });
  const waiting = versions.data?.versions?.filter((v) => v.status === 'candidate') ?? [];
  const latest = waiting.reduce((number, v) => Math.max(number, v.version), 0);
  if (!enabled || !latest) return null;
  return (
    <aside className="conversation-refresh">
      <span>{t('page.pendingKnowledge', { count: waiting.length })}</span>
      <CandidateReviewLink version={latest} />
    </aside>
  );
}
