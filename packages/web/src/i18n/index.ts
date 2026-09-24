/**
 * The screen's language: Korean, Japanese or English. The first visit follows the
 * browser; a choice made in the header is kept in this browser (localStorage).
 * Data (table names, what the analysis wrote, answers) is shown as it is.
 */
import i18n from 'i18next';
import LanguageDetector from 'i18next-browser-languagedetector';
import { initReactI18next } from 'react-i18next';
import { ko, resources } from './resources';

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

void i18n
  .use(LanguageDetector)
  .use(initReactI18next)
  .init({
    resources,
    supportedLngs: LANGUAGES.map((l) => l.code),
    // ko-KR, ja-JP, en-US: the language, not the region.
    nonExplicitSupportedLngs: true,
    load: 'languageOnly',
    fallbackLng: 'en',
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

/** The current language, for Intl formats (numbers, dates). */
export function locale(): Language {
  const current = i18n.resolvedLanguage;
  return LANGUAGES.some((l) => l.code === current) ? (current as Language) : 'en';
}

export default i18n;
