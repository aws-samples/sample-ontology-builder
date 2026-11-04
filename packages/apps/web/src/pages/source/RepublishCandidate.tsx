import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { knowledgeApi } from '../../lib/knowledge';
import { keys } from '../../lib/query-keys';
import { LoadError } from '../../components/LoadError';
import { CandidateReviewLink } from './CandidateReview';

export function RepublishCandidate({
  projectId,
  version,
  current,
  candidate,
}: {
  projectId: string;
  version: number;
  current: number;
  candidate: boolean;
}) {
  const { t } = useTranslation('knowledge');
  const client = useQueryClient();
  const [confirming, setConfirming] = useState(false);
  const key = [...keys.knowledge.versionChanges(projectId, version), 'publication'];
  const status = useQuery({
    queryKey: key,
    queryFn: () => knowledgeApi.publication(projectId, version),
    refetchInterval: (query) => (query.state.data?.status === 'running' ? 5000 : false),
  });
  const job = status.data;
  useEffect(() => {
    if (job?.status === 'succeeded')
      void client.invalidateQueries({ queryKey: keys.knowledge.all(projectId) });
  }, [client, projectId, job?.id, job?.status]);
  const start = useMutation({
    mutationFn: () => knowledgeApi.republish(projectId, version),
    onSuccess: (made) => {
      client.setQueryData(key, made);
      setConfirming(false);
    },
    onError: () => {
      void status.refetch();
    },
  });
  if (job?.status === 'running') return <p role="status">{t('versions.republishWorking')}</p>;
  if (job?.status === 'succeeded' && job.version != null)
    return (
      <div className="version-restore">
        <p>
          {t(job.version === current ? 'versions.republishUnchanged' : 'versions.republishReady')}
        </p>
        {job.version !== current && <CandidateReviewLink version={job.version} />}
      </div>
    );
  if (!candidate) return null;
  return (
    <div className="version-restore">
      <p>{t('versions.republishHint')}</p>
      {job?.status === 'failed' && <p role="status">{t('versions.republishFailed')}</p>}
      {status.isError && (
        <LoadError error={status.error} compact onRetry={() => void status.refetch()} />
      )}
      {start.isError && <LoadError error={start.error} compact />}
      {confirming ? (
        <>
          <p>{t('versions.republishConfirm')}</p>
          <button
            type="button"
            className="draft-button"
            disabled={start.isPending}
            onClick={() => start.mutate()}
          >
            {t('versions.republish')}
          </button>
          <button
            type="button"
            className="draft-button"
            disabled={start.isPending}
            onClick={() => setConfirming(false)}
          >
            {t('versions.cancel')}
          </button>
        </>
      ) : (
        <button
          type="button"
          className="draft-button"
          disabled={status.isPending || status.isError}
          onClick={() => setConfirming(true)}
        >
          {t('versions.republish')}
        </button>
      )}
    </div>
  );
}
