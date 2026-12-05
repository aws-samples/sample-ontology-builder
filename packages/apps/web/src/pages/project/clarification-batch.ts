import type { ClarificationBatchItem, ClarifyReply, Question } from '../../lib/questions';
import { withinQuestionLimit } from '../../lib/question-limit';
import { readScopeSelection } from './ScopeSelectionCard';

export type ClarificationOffer = {
  question: Question;
  snapshot: Omit<ClarificationBatchItem, 'reply'>;
  signature: string;
};
export type ClarificationDraft = {
  signature: string;
  choice: number | 'text' | null;
  text: string;
  remember: boolean;
  selected: number[];
  sent: boolean;
};

export function isPendingClarification(question: Question): boolean {
  return (
    question.status === 'needs_clarification' &&
    !question.withheld &&
    !question.cancel_requested &&
    Boolean(question.answer?.clarification)
  );
}

export function clarificationOffer(question: Question): ClarificationOffer | undefined {
  if (
    question.withheld ||
    question.cancel_requested ||
    !question.answer?.clarification ||
    !['needs_clarification', 'clarified'].includes(question.status)
  )
    return undefined;
  const scope = readScopeSelection(question.answer.scope_selection);
  if (question.answer.scope_selection && !scope) return undefined;
  const snapshot = {
    question_id: question.id,
    knowledge_version: question.answer.knowledge_version,
    clarification: question.answer.clarification,
    scope_selection: scope ?? null,
  };
  return { question, snapshot, signature: JSON.stringify(snapshot) };
}

export function emptyClarificationDraft(offer: ClarificationOffer): ClarificationDraft {
  const scope = offer.snapshot.scope_selection;
  return {
    signature: offer.signature,
    choice: offer.snapshot.clarification?.options.length ? null : 'text',
    text: '',
    remember: false,
    sent: false,
    selected:
      scope && scope.parts.length <= scope.max_selected
        ? scope.parts.map((part) => part.index)
        : [],
  };
}

export function clarificationReply(
  offer: ClarificationOffer,
  draft: ClarificationDraft,
): ClarifyReply | undefined {
  const scope = offer.snapshot.scope_selection;
  if (scope) {
    const selected = scope.parts.filter((part) => draft.selected.includes(part.index));
    return selected.length > 0 && selected.length <= scope.max_selected
      ? { scope_selection_id: scope.id, selected_parts: selected.map((part) => part.index) }
      : undefined;
  }
  const relationship = offer.snapshot.clarification?.options.some((option) => option.join_path);
  const remember =
    !relationship && offer.snapshot.clarification?.kind !== 'choice' && draft.remember;
  if (draft.choice === 'text') {
    // Own words past the limit are no reply yet: kept as written, waiting to be shortened.
    return draft.text.trim() && withinQuestionLimit(draft.text)
      ? { text: draft.text.trim(), remember }
      : undefined;
  }
  return draft.choice !== null && offer.snapshot.clarification?.options[draft.choice]
    ? { option: draft.choice, remember }
    : undefined;
}
