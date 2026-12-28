import { useTranslation } from 'react-i18next';
import { useNow } from '../../components/useNow';
import type { Question } from '../../lib/questions';
import { ThinkingIndicator } from '../../components/ThinkingIndicator';
import { timeText } from './progress-trace';

/** Initial/legacy questions use the same fixed indicator as an agent turn. */
export function QuestionProgress({
  label,
  since,
  stage,
  step,
}: {
  since: string;
  label?: string;
  stage?: Question['stage'];
  step?: Question['step'];
  tried?: Question['tried'];
}) {
  const { t } = useTranslation('agent');
  const now = useNow(true);
  const seconds = Math.max(0, Math.floor((now - Date.parse(since)) / 1000));
  const activity = label
    ? undefined
    : step
      ? t(`query.${step}`)
      : stage
        ? t('query.interpret')
        : t('phases.understand.title');
  return (
    <div className="question-progress">
      <ThinkingIndicator
        label={label}
        activity={activity}
        elapsed={seconds >= 8 ? timeText(t, seconds) : undefined}
      />
    </div>
  );
}
