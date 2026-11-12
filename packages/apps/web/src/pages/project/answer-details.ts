import type { Question } from '../../lib/questions';

/** Whether an answer has details to explore: settled, answered, and still the person's to read. */
export function hasAnswerDetails(question: Question): boolean {
  return Boolean(
    !question.withheld &&
    !question.cancel_requested &&
    question.status === 'answered' &&
    question.answer?.status === 'answered',
  );
}
