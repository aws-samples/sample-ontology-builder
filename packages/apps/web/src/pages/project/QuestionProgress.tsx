import type { Question } from '../../lib/questions';
import { ThinkingIndicator } from '../../components/ThinkingIndicator';

/** Initial/legacy questions use the same fixed indicator as an agent turn. */
export function QuestionProgress({
  label,
}: {
  since: string;
  label?: string;
  stage?: Question['stage'];
  step?: Question['step'];
  tried?: Question['tried'];
}) {
  return (
    <div className="question-progress">
      <ThinkingIndicator label={label} />
    </div>
  );
}
