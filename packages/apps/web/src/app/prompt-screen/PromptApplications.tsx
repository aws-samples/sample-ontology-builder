import { useTranslation } from 'react-i18next';
import { locale } from '../../i18n';
import { shortId, type PromptApplication } from '../../lib/prompt-screen';

/** When an application was made, in the reader's language (as stored when unreadable). */
export function appliedAt(at: string): string {
  const when = new Date(at);
  return Number.isNaN(when.getTime()) ? at : when.toLocaleString(locale());
}

/** Every application made from the screen, newest first: who applied which set, when. */
export function PromptApplications({
  history,
  live,
  deployed,
  blocked,
  onOpen,
}: {
  history: PromptApplication[];
  live: string;
  deployed: string;
  /** Unsaved changes: another set cannot be opened over them. */
  blocked: boolean;
  onOpen: (setId: string) => void;
}) {
  const { t } = useTranslation('prompts');
  if (history.length === 0) return <p className="field-hint">{t('history.empty')}</p>;
  return (
    <ol className="prompt-history">
      {history.map((item, at) => (
        <li key={`${item.set_id}-${item.at}-${at}`}>
          <div>
            <code title={item.set_id}>{shortId(item.set_id)}</code>
            {item.set_id === deployed && <span data-mark="repository">{t('repository')}</span>}
            {at === 0 && item.set_id === live && <span data-mark="live">{t('history.now')}</span>}
          </div>
          <small>
            {item.by} · {appliedAt(item.at)}
          </small>
          {item.previous && (
            <small title={item.previous}>
              {t('history.previous', { id: shortId(item.previous) })}
            </small>
          )}
          <button
            type="button"
            disabled={blocked}
            title={blocked ? t('history.blocked') : undefined}
            onClick={() => onOpen(item.set_id)}
          >
            {t('history.open')}
          </button>
        </li>
      ))}
    </ol>
  );
}
