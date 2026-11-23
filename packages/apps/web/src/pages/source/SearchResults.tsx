import { useTranslation } from 'react-i18next';
import { columnName, tableTitle, shownLabel } from '../../lib/knowledge';
import type { Focus } from './knowledge-focus';
import { FOUND_KINDS, foundCount, type Found } from './knowledge-search';

// A kind shows its first few; the rest are a count, and the search narrows them.
const SHOWN = 8;

/** What a search found across the knowledge, by kind; each opens where it lives. */
export function SearchResults({
  words,
  found,
  onFocus,
}: {
  words: string;
  found: Found;
  onFocus: (focus: Focus) => void;
}) {
  const { t } = useTranslation('concepts');
  const count = foundCount(found);
  const items = {
    concepts: found.concepts.map((c) => ({
      key: c.concept.name,
      title: shownLabel(c.concept, c.concept.name),
      detail: c.concept.synonyms.join(' · '),
      focus: { kind: 'concept', id: c.concept.name } as Focus,
    })),
    terms: found.terms.map((term) => ({
      key: term.term,
      title: `#${term.term}`,
      detail: term.meaning,
      focus: { kind: 'list', list: 'concepts' } as Focus,
    })),
    metrics: found.metrics.map(({ metric, table }) => ({
      key: metric.id,
      title: shownLabel(metric, metric.name),
      detail: table ? tableTitle(table) : metric.table,
      focus: { kind: 'table', id: metric.table, tab: 'metrics', item: metric.id } as Focus,
    })),
    tables: found.tables.map((table) => ({
      key: table.id,
      title: tableTitle(table),
      detail: table.name,
      focus: { kind: 'table', id: table.id } as Focus,
    })),
    columns: found.columns.map(({ table, column }) => ({
      key: `${table.id}.${column.name}`,
      title: columnName(table, column.name),
      detail: `${tableTitle(table)} · ${column.name}`,
      focus: { kind: 'table', id: table.id, tab: 'columns', item: column.name } as Focus,
    })),
    codes: found.codes.map(({ table, column, code, label }) => ({
      key: `${table.id}.${column}=${code}`,
      title: label ? `${code} · ${label}` : code,
      detail: `${tableTitle(table)} · ${column}`,
      focus: { kind: 'table', id: table.id, tab: 'columns', item: column } as Focus,
    })),
  };
  return (
    <div className="inspector">
      <header className="inspector-head">
        <p className="inspector-kind">{t('search.kind')}</p>
        <h3>{t('search.title', { words, count })}</h3>
      </header>
      {count === 0 && <p className="inspector-note">{t('search.none')}</p>}
      {FOUND_KINDS.map((kind) =>
        items[kind].length ? (
          <section key={kind} className="item-group">
            <h5>
              {t(`search.${kind}`)} <span>{items[kind].length}</span>
            </h5>
            <ul className="item-list">
              {items[kind].slice(0, SHOWN).map((item) => (
                <li key={item.key} className="item">
                  <button type="button" className="item-head" onClick={() => onFocus(item.focus)}>
                    <span>
                      <strong>{item.title}</strong>
                      {item.detail && <small>{item.detail}</small>}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
            {items[kind].length > SHOWN && (
              <p className="inspector-note">
                {t('search.more', { count: items[kind].length - SHOWN })}
              </p>
            )}
          </section>
        ) : null,
      )}
    </div>
  );
}
