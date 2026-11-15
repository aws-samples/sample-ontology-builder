/**
 * The screen's language: Korean, Japanese or English. The first visit follows the
 * browser; a choice made in the header is kept in this browser (localStorage).
 * Data (table names, what the analysis wrote, answers) is shown as it is.
 */
import i18n from 'i18next';
import LanguageDetector from 'i18next-browser-languagedetector';
import { initReactI18next } from 'react-i18next';
import { ko, load, resources } from './resources';

export const LANGUAGES = [
  { code: 'ko', label: '한국어' },
  { code: 'ja', label: '日本語' },
  { code: 'en', label: 'English' },
] as const;

export type Language = (typeof LANGUAGES)[number]['code'];

export const LANGUAGE_KEY = 'knoria.language';

declare module 'i18next' {
  interface CustomTypeOptions {
    defaultNS: 'common';
    resources: typeof ko;
  }
}

// The languages other than Korean, fetched when they are asked for (resources.ts).
const fetched = {
  type: 'backend' as const,
  init() {},
  read(language: string, namespace: string, done: (error: unknown, data?: unknown) => void) {
    if (language !== 'en' && language !== 'ja') return done(null, {});
    load(language).then(
      (bundles) => done(null, bundles[namespace]),
      (error: unknown) => done(error),
    );
  },
};

/** Settled when the language the screen opens in is here: the app is drawn after it. */
export const ready = i18n
  .use(LanguageDetector)
  .use(fetched)
  .use(initReactI18next)
  .init({
    resources,
    partialBundledLanguages: true,
    supportedLngs: LANGUAGES.map((l) => l.code),
    // ko-KR, ja-JP, en-US: the language, not the region.
    nonExplicitSupportedLngs: true,
    load: 'languageOnly',
    // Every language holds every key (typed by Korean's): nothing falls back, and Korean,
    // already here, is what would.
    fallbackLng: 'ko',
    ns: Object.keys(ko),
    defaultNS: 'common',
    detection: {
      order: ['localStorage', 'navigator'],
      caches: ['localStorage'],
      lookupLocalStorage: LANGUAGE_KEY,
    },
    interpolation: { escapeValue: false },
    returnNull: false,
  });

const setDocumentLanguage = (language: string) => {
  document.documentElement.lang = language;
};
setDocumentLanguage(i18n.resolvedLanguage ?? 'en');
i18n.on('languageChanged', setDocumentLanguage);

/** The cookie the MCP sign-in pages open in (oauth_http.language); they cannot read
 * localStorage, and run no script. A choice made there writes the same cookie. */
export const LANGUAGE_COOKIE = '__Host-knoria-language';

export function rememberLanguage(language: string) {
  const code = language.split('-')[0];
  if (!LANGUAGES.some((l) => l.code === code)) return;
  document.cookie = `${LANGUAGE_COOKIE}=${code}; Path=/; Secure; SameSite=Lax; Max-Age=31536000`;
}
rememberLanguage(i18n.resolvedLanguage ?? 'en');
i18n.on('languageChanged', rememberLanguage);

/** The current language, for Intl formats (numbers, dates). */
export function locale(): Language {
  // Stored knowledge forms use primary language codes, even when the browser
  // resolves a regional tag such as en-US or ja-JP.
  const current = i18n.resolvedLanguage?.split('-')[0];
  return LANGUAGES.some((l) => l.code === current) ? (current as Language) : 'en';
}

export default i18n;
