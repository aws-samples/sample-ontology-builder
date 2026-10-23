import { locale } from '../i18n';

/**
 * Words prepared in the project's languages where they were made (an analysis, a
 * proposal, the knowledge's translation job) and read here as they are kept: one pick for
 * every screen. Nothing is asked of a model when a screen is drawn or its language changes.
 */

/** Which of the project's languages a thing's words are prepared in (core.documents.texts). */
export type Readiness = 'ready' | 'preparing';

/** The words of one thing in a language, as kept (a TextForm's words). */
export type Words = { label?: string; description?: string; synonyms?: string[] };

/**
 * How a thing's words are held: its own (base) words, its forms by language, and, where the
 * API says so, the language its own words are in and which others are ready or preparing.
 */
export type Worded = Words & {
  forms?: Record<string, Words | undefined>;
  base?: string;
  languages?: Record<string, Readiness>;
};

/**
 * `base`: the thing's own words (the screen's language is theirs, or the project offers
 * no other); `ready`: its form in the screen's language; `preparing`: the project offers
 * that language but its words are not prepared yet, so the own words are shown and must be
 * marked as such, never passed off as that language's.
 */
export type Picked = {
  label: string;
  description: string;
  synonyms: string[];
  state: 'base' | 'ready' | 'preparing';
  /** The language the words shown are in, when it is known. */
  language?: string;
};

export function pickText(item: Worded, language: string = locale()): Picked {
  const own = {
    label: item.label ?? '',
    description: item.description ?? '',
    synonyms: item.synonyms ?? [],
  };
  if (item.base && language === item.base) return { ...own, state: 'base', language };
  const form = item.forms?.[language];
  if (form && (form.label || form.description || form.synonyms?.length)) {
    return {
      label: form.label || own.label,
      description: form.description || own.description,
      synonyms: form.synonyms?.length ? form.synonyms : own.synonyms,
      state: 'ready',
      language,
    };
  }
  const offered = item.languages && language in item.languages;
  return { ...own, state: offered ? 'preparing' : 'base', language: item.base };
}

/** A thing's texts as the review API returns them (candidate_texts.view). */
export type KeptTexts = {
  base: string;
  forms: Record<string, Words>;
  languages: Record<string, Readiness>;
};

/** `pickText` over a thing's own words and the texts the API kept for it. */
export function pickKept(own: Words, texts?: KeptTexts, language?: string): Picked {
  return pickText(
    { ...own, forms: texts?.forms, base: texts?.base, languages: texts?.languages },
    language,
  );
}

/** Texts kept by language (an answer's evidence: language -> text) as forms to pick from. */
export function textForms(texts?: Record<string, string>): Record<string, Words> | undefined {
  if (!texts) return undefined;
  return Object.fromEntries(
    Object.entries(texts).map(([lang, text]) => [lang, { description: text }]),
  );
}
