import { useTranslation } from 'react-i18next';
import { promptGroups, type PromptRefusal } from '../../lib/prompt-screen';

/** The prompts the screen may change (a few agents' instructions), one card each: what it
 * is, what it steers, and how it stands. */
export function PromptList({
  names,
  selected,
  onSelect,
  edited,
  unsaved,
  refused,
}: {
  names: string[];
  selected: string | undefined;
  onSelect: (name: string) => void;
  /** Differ from the deployment's (the repository's) text in the set shown. */
  edited: Set<string>;
  /** Changed here and not stored yet. */
  unsaved: Set<string>;
  refused: Record<string, PromptRefusal>;
}) {
  const { t } = useTranslation('prompts');
  const ordered = promptGroups(names).flatMap(({ names }) => names);
  return (
    <ul className="prompt-cards">
      {ordered.map((name) => (
        <li key={name}>
          <button
            type="button"
            aria-current={name === selected || undefined}
            title={name}
            onClick={() => onSelect(name)}
          >
            <span className="prompt-card-head">
              <strong>{t(`labels.${name}` as never, { defaultValue: name })}</strong>
              <span className="prompt-marks">
                {refused[name] ? (
                  <span data-mark="refused">{t('marks.refused')}</span>
                ) : (
                  unsaved.has(name) && <span data-mark="unsaved">{t('marks.unsaved')}</span>
                )}
                {edited.has(name) && <span data-mark="edited">{t('marks.edited')}</span>}
              </span>
            </span>
            <span className="prompt-card-about">
              {t(`about.${name}` as never, { defaultValue: '' })}
            </span>
            <code>{name}</code>
          </button>
        </li>
      ))}
    </ul>
  );
}
