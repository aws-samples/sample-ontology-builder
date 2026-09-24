import { Search } from 'lucide-react';
import { useEffect, useRef } from 'react';
import type { CodeDomain, ColumnKnowledge } from '../../lib/knowledge';

/** Scrolls the opened item into view when something else (the map, a list) opened it. */
export function useRevealed<T extends HTMLElement>(open: boolean) {
  const ref = useRef<T>(null);
  useEffect(() => {
    if (open) ref.current?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }, [open]);
  return ref;
}

export function Filter({
  value,
  placeholder,
  onChange,
}: {
  value: string;
  placeholder: string;
  onChange: (value: string) => void;
}) {
  return (
    <label className="inspector-filter">
      <Search size={14} aria-hidden="true" />
      <input
        type="search"
        aria-label={placeholder}
        placeholder={placeholder}
        value={value}
        onChange={(event) => onChange(event.target.value)}
      />
    </label>
  );
}

/** Whether any of the texts contains what was typed; nothing typed matches everything. */
export function matches(words: string, ...texts: (string | null | undefined)[]): boolean {
  const typed = words.trim().toLocaleLowerCase('ko');
  return !typed || texts.join(' ').toLocaleLowerCase('ko').includes(typed);
}

export function CodeValues({
  column,
  domain,
  limit = 8,
}: {
  column?: ColumnKnowledge;
  domain: CodeDomain | undefined;
  limit?: number;
}) {
  const all = domain
    ? Object.entries(domain.values)
    : (column?.values ?? []).map((v) => [v, ''] as const);
  if (!all.length) return null;
  return (
    <span className="code-values">
      {all.slice(0, limit).map(([code, name]) => (
        <span key={code} className="code-chip" title={name || undefined}>
          {code}
          {name && name !== code && <small>{name}</small>}
        </span>
      ))}
      {all.length > limit && <span className="code-more">+{all.length - limit}</span>}
    </span>
  );
}

/** How many rows found their partner, as a bar and a number. */
export function Coverage({ share, partial }: { share: number | null; partial: boolean }) {
  if (share === null) return <span className="coverage">측정값 없음</span>;
  return (
    <span className="coverage" data-partial={partial}>
      <span className="coverage-bar" aria-hidden="true">
        <span style={{ width: `${Math.round(share * 100)}%` }} />
      </span>
      {Math.round(share * 100)}%
    </span>
  );
}
