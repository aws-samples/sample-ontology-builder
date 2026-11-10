import { Check } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { Answer } from '../../lib/questions';

/**
 * An answer another path gave, confirmed by its person as an example to learn from:
 * asked after its evidence is read, so it sits under the evidence.
 */
export function VerifyAnswer({
  answer,
  verified,
  onVerify,
}: {
  answer: Answer;
  verified: boolean;
  onVerify?: () => void;
}) {
  const { t } = useTranslation('project');
  if (!answer.engine || answer.engine === 'queryspec') return null;
  if (verified) {
    return (
      <p className="answer-verify-line">
        <small className="answer-verified">
          <Check size={13} aria-hidden="true" />
          {t('paths.verified')}
        </small>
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
