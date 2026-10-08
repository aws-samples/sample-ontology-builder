import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';

const PAGE_SIZE = 50;

/** Search and pagination change the view, never the selection submitted by the form. */
export function DatabasePicker({
  databases,
  selected,
  onChange,
  unit,
}: {
  databases: string[];
  selected: string[];
  onChange: (selected: string[]) => void;
  unit: string;
}) {
  const { t } = useTranslation('sources');
  const [search, setSearch] = useState('');
  const [selectedOnly, setSelectedOnly] = useState(false);
  const [page, setPage] = useState(0);
  const chosen = new Set(selected);
  const searchable = databases.length > 8;
  const query = searchable ? search.trim().toLowerCase() : '';
  const matches = databases.filter(
    (name) =>
      name.toLowerCase().includes(query) && (!searchable || !selectedOnly || chosen.has(name)),
  );
  const pages = Math.max(1, Math.ceil(matches.length / PAGE_SIZE));
  const shownPage = Math.min(page, pages - 1);
  const visible = matches.slice(shownPage * PAGE_SIZE, (shownPage + 1) * PAGE_SIZE);
  const allChosen = matches.length > 0 && matches.every((name) => chosen.has(name));

  function toggle(name: string) {
    onChange(chosen.has(name) ? selected.filter((item) => item !== name) : [...selected, name]);
  }

  function toggleMatches() {
    const matching = new Set(matches);
    onChange(
      allChosen
        ? selected.filter((name) => !matching.has(name))
        : [...selected, ...matches.filter((name) => !chosen.has(name))],
    );
  }

  return (
    <div className="database-picker">
      {searchable && (
        <label className="field">
          {t('connect.searchDatabases', { unit })}
          <input
            type="search"
            value={search}
            placeholder={t('connect.searchPlaceholder')}
            onChange={(event) => {
              setSearch(event.target.value);
              setPage(0);
            }}
            onKeyDown={(event) => {
              if (event.key === 'Enter') event.preventDefault();
            }}
          />
        </label>
      )}
      {databases.length > 1 && (
        <div className="database-picker-summary">
          <span role="status">
            {t('connect.selectionCount', { total: databases.length, count: selected.length })}
          </span>
          {searchable && (
            <label>
              <input
                type="checkbox"
                checked={selectedOnly}
                onChange={(event) => {
                  setSelectedOnly(event.target.checked);
                  setPage(0);
                }}
              />
              {t('connect.selectedOnly')}
            </label>
          )}
        </div>
      )}
      {searchable && (
        <div className="database-picker-tools">
          <span>{t('connect.matchCount', { count: matches.length })}</span>
          <Button variant="ghost" disabled={matches.length === 0} onClick={toggleMatches}>
            {t(
              query
                ? allChosen
                  ? 'connect.clearMatches'
                  : 'connect.selectMatches'
                : allChosen
                  ? 'connect.clearAll'
                  : 'connect.selectAll',
              { count: matches.length },
            )}
          </Button>
        </div>
      )}
      <fieldset className="connect-databases" key={`${query}/${selectedOnly}/${shownPage}`}>
        <legend className="visually-hidden">{unit}</legend>
        {visible.length === 0 ? (
          <p className="database-picker-empty">{t('connect.noMatches')}</p>
        ) : (
          visible.map((database) => (
            <label key={database}>
              <input
                type="checkbox"
                checked={chosen.has(database)}
                onChange={() => toggle(database)}
              />
              <span>{database}</span>
            </label>
          ))
        )}
      </fieldset>
      {pages > 1 && (
        <nav className="database-picker-pages" aria-label={t('connect.listPages')}>
          <Button variant="ghost" disabled={shownPage === 0} onClick={() => setPage(shownPage - 1)}>
            {t('connect.previousPage')}
          </Button>
          <span>{t('connect.pageCount', { page: shownPage + 1, total: pages })}</span>
          <Button
            variant="ghost"
            disabled={shownPage === pages - 1}
            onClick={() => setPage(shownPage + 1)}
          >
            {t('connect.nextPage')}
          </Button>
        </nav>
      )}
    </div>
  );
}
