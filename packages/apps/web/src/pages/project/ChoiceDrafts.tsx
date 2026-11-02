import {
  Fragment,
  createContext,
  useContext,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import type { Question } from '../../lib/questions';
import {
  clarificationOffer,
  emptyClarificationDraft,
  type ClarificationDraft,
  type ClarificationOffer,
} from './clarification-batch';

export type DiscardedChoiceDraft = {
  projectId: string;
  conversationId: string;
  questionId: string;
  signature: string;
};
type Entry = DiscardedChoiceDraft & { draft: ClarificationDraft; weight: number };
const MAX_DRAFTS = 128;
const MAX_CHARACTERS = 1_000_000;
const copy = (draft: ClarificationDraft): ClarificationDraft => ({
  ...draft,
  selected: [...draft.selected],
  sent: false,
});
const identity = (project: string, offer: ClarificationOffer) =>
  JSON.stringify([project, offer.question.conversation_id, offer.question.id, offer.signature]);

/** Memory belongs to one mounted conversation UI, never a module singleton or browser storage. */
export function createChoiceDraftStore() {
  const entries = new Map<string, Entry>();
  let characters = 0;
  const remove = (key: string, discarded: DiscardedChoiceDraft[]) => {
    const entry = entries.get(key);
    if (!entry) return;
    entries.delete(key);
    characters -= entry.weight;
    discarded.push({
      projectId: entry.projectId,
      conversationId: entry.conversationId,
      questionId: entry.questionId,
      signature: entry.signature,
    });
  };
  return {
    read(project: string, offer: ClarificationOffer): ClarificationDraft {
      const kept = entries.get(identity(project, offer));
      return kept ? copy(kept.draft) : emptyClarificationDraft(offer);
    },
    write(project: string, offer: ClarificationOffer, draft: ClarificationDraft) {
      const discarded: DiscardedChoiceDraft[] = [];
      const key = identity(project, offer);
      for (const [otherKey, entry] of entries)
        if (
          otherKey !== key &&
          entry.projectId === project &&
          entry.conversationId === offer.question.conversation_id &&
          entry.questionId === offer.question.id
        )
          remove(otherKey, discarded);
      const old = entries.get(key);
      if (old) {
        entries.delete(key);
        characters -= old.weight;
      }
      const weight = draft.text.length + offer.signature.length + draft.selected.length * 8;
      entries.set(key, {
        projectId: project,
        conversationId: offer.question.conversation_id,
        questionId: offer.question.id,
        signature: offer.signature,
        draft: copy({ ...draft, signature: offer.signature }),
        weight,
      });
      characters += weight;
      while (entries.size > MAX_DRAFTS || characters > MAX_CHARACTERS)
        remove(entries.keys().next().value!, discarded);
      return discarded;
    },
    prune(project: string, questions: Question[]) {
      const known = new Map(
        questions.map((question) => [`${question.conversation_id}\0${question.id}`, question]),
      );
      const discarded: DiscardedChoiceDraft[] = [];
      for (const [key, entry] of entries) {
        if (entry.projectId !== project) continue;
        const question = known.get(`${entry.conversationId}\0${entry.questionId}`);
        // Missing records can be another conversation or a delayed fetch. Only explicit
        // completion, access revocation or an updated offer invalidates a saved draft.
        if (!question) continue;
        const offer = clarificationOffer(question);
        if (question.status !== 'needs_clarification' || offer?.signature !== entry.signature)
          remove(key, discarded);
      }
      return discarded;
    },
  };
}

type DraftContext = {
  read: (offer: ClarificationOffer) => ClarificationDraft;
  write: (offer: ClarificationOffer, draft: ClarificationDraft) => void;
};
const Context = createContext<DraftContext>({ read: emptyClarificationDraft, write: () => {} });

export function ChoiceDrafts({
  projectId,
  questions,
  onDiscard,
  children,
}: {
  projectId: string;
  questions: Question[];
  onDiscard?: (entries: DiscardedChoiceDraft[]) => void;
  children: ReactNode;
}) {
  const [store] = useState(createChoiceDraftStore);
  const discard = useRef(onDiscard);
  useLayoutEffect(() => {
    discard.current = onDiscard;
  }, [onDiscard]);
  useLayoutEffect(() => {
    const removed = store.prune(projectId, questions);
    if (removed.length) discard.current?.(removed);
  }, [store, projectId, questions]);
  const value = useMemo<DraftContext>(
    () => ({
      read: (offer) => store.read(projectId, offer),
      write: (offer, draft) => {
        const removed = store.write(projectId, offer, draft);
        if (removed.length) discard.current?.(removed);
      },
    }),
    [store, projectId],
  );
  return (
    <Context.Provider value={value}>
      <Fragment key={projectId}>{children}</Fragment>
    </Context.Provider>
  );
}

export const useChoiceDrafts = () => useContext(Context);
