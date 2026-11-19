import { useTranslation } from 'react-i18next';
import { promptGroups, type PromptRefusal } from '../../lib/prompt-screen';

/** The prompts of a set by part (question, query, …), each marked by how it stands. */
export function PromptList({
  names,
  selected,
  onSelect,
  edited,
  unsaved,
  refused,
  filter,
  onFilter,
}: {
  names: string[];
  selected: string | undefined;
  onSelect: (name: string) => void;
  /** Differ from the deployment's (the repository's) text in the set shown. */
  edited: Set<string>;
  /** Changed here and not stored yet. */
  unsaved: Set<string>;
  refused: Record<string, PromptRefusal>;
  filter: string;
  onFilter: (filter: string) => void;
}) {
  const { t } = useTranslation('prompts');
  const words = filter.trim().toLowerCase();
  const groups = promptGroups(names.filter((name) => name.toLowerCase().includes(words)));
  return (
    <div className="prompt-list">
      <input
        type="search"
        className="prompt-list-filter"
        aria-label={t('filter')}
        placeholder={t('filter')}
        value={filter}
        onChange={(event) => onFilter(event.target.value)}
      />
      {groups.length === 0 && <p className="field-hint">{t('noMatch')}</p>}
      {groups.map(({ group, names }) => (
        <section key={group} aria-label={t(`groups.${group}` as never, { defaultValue: group })}>
          <h3>
            {t(`groups.${group}` as never, { defaultValue: group })}
            <span>{names.length}</span>
          </h3>
          <ul>
            {names.map((name) => (
              <li key={name}>
                <button
                  type="button"
                  aria-current={name === selected || undefined}
                  title={name}
                  onClick={() => onSelect(name)}
                >
                  <span className="prompt-label">
                    {t(`labels.${name}` as never, { defaultValue: name })}
                    <code>{name}</code>
                  </span>
                  <span className="prompt-marks">
                    {refused[name] ? (
                      <span data-mark="refused">{t('marks.refused')}</span>
                    ) : (
                      unsaved.has(name) && <span data-mark="unsaved">{t('marks.unsaved')}</span>
                    )}
                    {edited.has(name) && <span data-mark="edited">{t('marks.edited')}</span>}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
}
