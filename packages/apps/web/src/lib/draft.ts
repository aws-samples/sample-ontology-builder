import { useEffect, useState, type Dispatch, type SetStateAction } from 'react';

/** The most of a draft kept: a question, not a document. */
export const DRAFT_LIMIT = 10_000;

/**
 * What is being written, kept for this tab only (sessionStorage, never localStorage):
 * a sign-in that expired and was begun again, or a reload, gives it back. Text only,
 * at most DRAFT_LIMIT characters; an empty draft is removed.
 */
export function useDraft(key: string): [string, Dispatch<SetStateAction<string>>] {
  const [text, setText] = useState(() => read(key));
  // A different key (another conversation) starts from its own draft.
  const [shownKey, setShownKey] = useState(key);
  if (shownKey !== key) {
    setShownKey(key);
    setText(read(key));
  }
  useEffect(() => {
    try {
      if (text) sessionStorage.setItem(key, text.slice(0, DRAFT_LIMIT));
      else sessionStorage.removeItem(key);
    } catch {
      // Storage full or refused: the draft is only not kept.
    }
  }, [key, text]);
  return [text, setText];
}

function read(key: string): string {
  try {
    return (sessionStorage.getItem(key) ?? '').slice(0, DRAFT_LIMIT);
  } catch {
    return '';
  }
}
