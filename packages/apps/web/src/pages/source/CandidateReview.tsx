import { useQuery } from '@tanstack/react-query';
import { GitCompare } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import { knowledgeApi, type KnowledgeVersion } from '../../lib/knowledge';
import { keys } from '../../lib/query-keys';
import { windowSearch } from '../project/window-url';

/**
 * What became of a candidate an analysis made, as the versions list says it now: still
 * waiting for review, applied, or discarded. An analysis's record keeps saying it made a
 * candidate; the version is what it is since. `null`: not a candidate's to ask.
 */
export function useCandidateStatus(
  projectId: string,
  version: number | null | undefined,
  candidate: boolean,
): KnowledgeVersion['status'] | null {
  const asked = candidate && version != null;
  const versions = useQuery({
    queryKey: keys.knowledge.versions(projectId),
    queryFn: () => knowledgeApi.versions(projectId),
    select: (data) => data.versions,
    enabled: asked,
  });
  if (!asked) return null;
  return versions.data?.find((v) => v.version === version)?.status ?? 'candidate';
}

/** The way to a candidate's review: the knowledge window on it, with what it changes. */
export function CandidateReviewLink({ version }: { version: number }) {
  const { t } = useTranslation('sourceContext');
  return (
    <Link
      className="candidate-review-link"
      to={{ search: windowSearch({ selected: 'knowledge', knowledgeVersion: version }) }}
    >
      <GitCompare size={13} aria-hidden="true" />
      {t('reviewCandidate', { version })}
    </Link>
  );
}
