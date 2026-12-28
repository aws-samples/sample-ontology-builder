import type {
  Clarification,
  ClarificationBatchItem,
  ClarifyReply,
  Question,
} from '../../lib/questions';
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

/** What a question back is about, and so whether its answer may be kept as a term. */
export function clarificationAbout(clarification: Clarification) {
  const relationship = clarification.options.some((option) => option.join_path);
  // A number for each value Knoria proposed is this conversation's assumption, never kept.
  const proposal = clarification.kind !== 'choice' && clarification.reads_as === 'mapping';
  // A value the question left open is this question's; only an unknown word is kept.
  const keepable = !relationship && !proposal && clarification.kind !== 'choice';
  return { relationship, proposal, keepable };
}

/** What to write in one's own words: a meaning, a way to connect, or the value to use. */
export function ownWordsHint(clarification: Clarification) {
  const { relationship, keepable } = clarificationAbout(clarification);
  return keepable
    ? 'clarify.ownWordsHint'
    : relationship
      ? 'clarify.ownRouteHint'
      : 'clarify.ownChoiceHint';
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
  const asked = offer.snapshot.clarification;
  const remember = Boolean(asked && clarificationAbout(asked).keepable && draft.remember);
  if (draft.choice === 'text') {
    // Own words past the limit are no reply yet: kept as written, waiting to be shortened.
    return draft.text.trim() && withinQuestionLimit(draft.text)
      ? { text: draft.text.trim(), remember }
      : undefined;
  }
  return draft.choice !== null && asked?.options[draft.choice]
    ? { option: draft.choice, remember }
    : undefined;
}
