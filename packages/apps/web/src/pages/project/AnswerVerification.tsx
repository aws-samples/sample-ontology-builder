import { useQuery } from '@tanstack/react-query';
import { Check } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { Answer } from '../../lib/questions';
import { questionsApi } from '../../lib/questions';
import { keys } from '../../lib/query-keys';

/**
 * An answer confirmed by its person: kept as an example questions alike are answered
 * with, and as a reference case expecting the values it gave, so a later change to the
 * knowledge shows whether it still answers the same. Asked after its evidence is read,
 * so it sits under the evidence. A confirmed answer whose case was taken away says so
 * and can be kept again.
 */
/** Its reference case taken away: said, and kept again on asking (verify keeps it again). */
function KeepAgain({
  projectId,
  verifiedId,
  onVerify,
}: {
  projectId: string;
  verifiedId: string;
  onVerify: () => void;
}) {
  const { t } = useTranslation('project');
  const examples = useQuery({
    queryKey: keys.verified(projectId),
    queryFn: () => questionsApi.verified(projectId),
    staleTime: 60_000,
  });
  if (!examples.data?.unpaired.includes(verifiedId)) return null;
  return (
    <button type="button" className="answer-verify" onClick={onVerify}>
      {t('paths.unpaired')}
    </button>
  );
}

export function VerifyAnswer({
  projectId,
  answer,
  verifiedId,
  onVerify,
}: {
  projectId?: string;
  answer: Answer;
  verifiedId?: string;
  onVerify?: () => void;
}) {
  const { t } = useTranslation('project');
  if (!answer.sql) return null;
  if (verifiedId) {
    return (
      <p className="answer-verify-line">
        <small className="answer-verified">
          <Check size={13} aria-hidden="true" />
          {t('paths.verified')}
        </small>
        {projectId && onVerify && (
          <KeepAgain projectId={projectId} verifiedId={verifiedId} onVerify={onVerify} />
        )}
      </p>
    );
  }
  if (!onVerify) return null;
  return (
    <p className="answer-verify-line">
      <button type="button" className="answer-verify" onClick={onVerify}>
        {t('paths.verify')}
      </button>
    </p>
  );
}
