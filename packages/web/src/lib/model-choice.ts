import { useState } from 'react';
import type { QuestionOptions } from './questions';

// The model a person picked for their questions, remembered for this browser: every
// question they ask names it, until they pick another. One the server no longer offers is
// read as its default.
export const MODEL_KEY = 'knoria-question-model';

function remembered(): string | null {
  try {
    return localStorage.getItem(MODEL_KEY);
  } catch {
    return null; // storage refused (a private window): the default, every time
  }
}

/** The model to ask with among `options` (none read yet: undefined, the server's default). */
export function chosenModel(options: QuestionOptions | undefined, picked: string | null) {
  if (!options) return undefined;
  return options.models.some((m) => m.id === picked) ? picked! : options.default_model;
}

/** The model picked, as offered, and how to pick another (kept for this browser). */
export function useModelChoice(options: QuestionOptions | undefined) {
  const [picked, setPicked] = useState<string | null>(remembered);
  const choose = (id: string) => {
    setPicked(id);
    try {
      localStorage.setItem(MODEL_KEY, id);
    } catch {
      // Not kept: it holds for this page.
    }
  };
  return [chosenModel(options, picked), choose] as const;
}
