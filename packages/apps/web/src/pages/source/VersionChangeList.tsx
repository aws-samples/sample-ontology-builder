import { ChevronDown, ChevronLeft, ChevronRight, Search } from 'lucide-react';
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Select } from '../../components/Select';
import type { Reached } from '../../lib/knowledge';
import { locale } from '../../i18n';
import type { ChangeLabel } from './version-change-labels';
import './version-change-list.css';

const PAGE_SIZE = 20;
const KINDS: Reached['kind'][] = [
  'concept',
  'relation',
  'relation_type',
  'metric',
  'term',
  'table',
  'column',
  'join',
  'code_list',
];
const HOW: Reached['how'][] = ['added', 'changed', 'removed', 'depends'];
export type ChangeFilter = {
  kind: Reached['kind'] | 'all';
  how: Reached['how'] | 'all';
};

/** Browse a large version diff in bounded pages, with original identifiers on demand. */
export function VersionChangeList({
  items,
  labelFor,
  initial,
}: {
  items: Reached[];
  labelFor: (item: Reached) => ChangeLabel;
  initial: ChangeFilter;
}) {
  const { t, i18n } = useTranslation('knowledge');
  const [kind, setKind] = useState<ChangeFilter['kind']>(initial.kind);
  const [how, setHow] = useState<ChangeFilter['how']>(initial.how);
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(0);
  const rows = useMemo(
    () =>
      items
        .map((item, index) => ({ item, index, ...labelFor(item) }))
        .sort(
          (a, b) =>
            KINDS.indexOf(a.item.kind) - KINDS.indexOf(b.item.kind) ||
            HOW.indexOf(a.item.how) - HOW.indexOf(b.item.how) ||
            a.index - b.index,
        ),
    [items, labelFor],
  );
  const counts = useMemo(() => {
    const result = new Map<Reached['kind'], number>();
    for (const item of items) result.set(item.kind, (result.get(item.kind) ?? 0) + 1);
    return result;
  }, [items]);
  const words = search.trim().toLocaleLowerCase(i18n.resolvedLanguage);
  const found = rows.filter(
    ({ item, title, context }) =>
      (kind === 'all' || item.kind === kind) &&
      (how === 'all' || item.how === how) &&
      (!words ||
        [title, context, item.label, item.id, item.through]
          .join(' ')
          .toLocaleLowerCase(i18n.resolvedLanguage)
          .includes(words)),
  );
  const pages = Math.max(1, Math.ceil(found.length / PAGE_SIZE));
  const current = Math.min(page, pages - 1);
  const shown = found.slice(current * PAGE_SIZE, (current + 1) * PAGE_SIZE);
  const turn = (next: number) => setPage(next);

  return (
    <section className="version-change-browser" aria-label={t('versions.browser.title')}>
      <div className="version-change-controls">
        <div className="version-change-types" role="group" aria-label={t('versions.browser.kind')}>
          <button
            type="button"
            aria-pressed={kind === 'all'}
            onClick={() => {
              setKind('all');
              setPage(0);
            }}
          >
            {t('versions.browser.all')} <strong>{items.length.toLocaleString(locale())}</strong>
          </button>
          {KINDS.filter((k) => counts.has(k)).map((k) => (
            <button
              key={k}
              type="button"
              aria-pressed={kind === k}
              onClick={() => {
                setKind(k);
                setPage(0);
              }}
            >
              {t(`impact.kind.${k}`)} <strong>{counts.get(k)!.toLocaleString(locale())}</strong>
            </button>
          ))}
        </div>
        <div className="version-change-search-row">
          <label className="version-change-search">
            <Search size={15} aria-hidden="true" />
            <input
              type="search"
              aria-label={t('versions.browser.search')}
              placeholder={t('versions.browser.search')}
              value={search}
              onChange={(event) => {
                setSearch(event.target.value);
                setPage(0);
              }}
            />
          </label>
          <Select
            aria-label={t('versions.browser.how')}
            value={how}
            onChange={(event) => {
              setHow(event.target.value as ChangeFilter['how']);
              setPage(0);
            }}
          >
            <option value="all">{t('versions.browser.allChanges')}</option>
            {HOW.map((value) => (
              <option key={value} value={value}>
                {t(`impact.how.${value}`)}
              </option>
            ))}
          </Select>
        </div>
        <div className="version-change-page">
          <span role="status">
            {t('versions.browser.range', {
              start: found.length ? current * PAGE_SIZE + 1 : 0,
              end: Math.min((current + 1) * PAGE_SIZE, found.length),
              total: found.length,
            })}
          </span>
          <nav aria-label={t('versions.browser.pages')}>
            <button
              type="button"
              disabled={current === 0}
              aria-label={t('versions.browser.previous')}
              onClick={() => turn(current - 1)}
            >
              <ChevronLeft size={16} aria-hidden="true" />
            </button>
            <span>
              {current + 1} / {pages}
            </span>
            <button
              type="button"
              disabled={current >= pages - 1}
              aria-label={t('versions.browser.next')}
              onClick={() => turn(current + 1)}
            >
              <ChevronRight size={16} aria-hidden="true" />
            </button>
          </nav>
        </div>
      </div>
      {shown.length === 0 ? (
        <p className="version-change-empty">{t('versions.browser.empty')}</p>
      ) : (
        <ul className="version-change-list">
          {shown.map(({ item, index, title, context }) => (
            <li key={`${item.how}:${item.kind}:${item.id}:${index}`}>
              <details className="version-change-entry">
                <summary
                  aria-label={`${t(`impact.kind.${item.kind}`)} · ${t(`impact.how.${item.how}`)} · ${t('versions.browser.detailsFor', { name: title })}`}
                >
                  <span className="version-change-kind">
                    <span>{t(`impact.kind.${item.kind}`)}</span>
                    <span className="version-change-how" data-how={item.how}>
                      {t(`impact.how.${item.how}`)}
                    </span>
                  </span>
                  <span className="version-change-name">
                    <strong>{title}</strong>
                    {context && <small>{context}</small>}
                  </span>
                  <ChevronDown size={15} aria-hidden="true" />
                </summary>
                <dl className="version-change-original">
                  <div>
                    <dt>{t('versions.browser.identifier')}</dt>
                    <dd>
                      <code>{item.id}</code>
                    </dd>
                  </div>
                  {item.label && item.label !== title && (
                    <div>
                      <dt>{t('versions.browser.original')}</dt>
                      <dd>{item.label}</dd>
                    </div>
                  )}
                  {item.through && (
                    <div>
                      <dt>{t('versions.browser.through')}</dt>
                      <dd>{item.through}</dd>
                    </div>
                  )}
                </dl>
              </details>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
