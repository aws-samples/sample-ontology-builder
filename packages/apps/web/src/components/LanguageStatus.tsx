import { Languages, RefreshCw } from 'lucide-react';
import type { ReactNode } from 'react';
import './language-status.css';

/** Per language but the base: how many hold its words (`done`), miss some (`missing`),
 * and hold a person's to read again (`review`, the knowledge's alone). */
export type LanguageCounts = Record<string, { done: number; missing: number; review?: number }>;

/**
 * What a project's other languages hold, one span a language, and an editor's retry of
 * what is missing: the knowledge's (source/LanguageForms) and the documents' line alike.
 */
export function LanguageStatus({
  label,
  counts,
  said,
  waiting,
  canRetry,
  retryLabel,
  onRetry,
  note,
  children,
}: {
  label: string;
  counts: LanguageCounts;
  /** A language's line: missing, to read again, or complete. */
  said: (lang: string, count: { done: number; missing: number; review?: number }) => string;
  waiting: boolean;
  canRetry: boolean;
  retryLabel: string;
  onRetry: () => void;
  /** What the last round could not do, after the languages. */
  note?: ReactNode;
  /** What is left after a retry, and any error, after the retry. */
  children?: ReactNode;
}) {
  const missing = Object.values(counts).reduce((n, c) => n + c.missing, 0);
  // Nothing to translate yet (no document read, no knowledge): "all done" would be said of
  // nothing.
  if (Object.values(counts).every((c) => !c.done && !c.missing && !c.review)) return null;
  return (
    <div className="translation-status" role="status">
      <Languages size={13} aria-hidden="true" />
      <span className="visually-hidden">{label}</span>
      {Object.entries(counts).map(([lang, c]) => (
        <span key={lang} className={c.missing ? 'missing' : c.review ? 'review' : 'complete'}>
          {said(lang, c)}
        </span>
      ))}
      {note}
      {canRetry && missing > 0 && (
        <button type="button" className="edit-button" disabled={waiting} onClick={onRetry}>
          <RefreshCw size={12} aria-hidden="true" />
          {retryLabel}
        </button>
      )}
      {children}
    </div>
  );
}
