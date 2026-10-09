import { useTranslation } from 'react-i18next';
import { HistoryPicker } from '../../components/HistoryPicker';
import { locale } from '../../i18n';
import type { RegistrationBrief } from '../../lib/evaluation-imports';

export function RegistrationHistory({
  sessions,
  current,
  busy,
  onPick,
}: {
  sessions: RegistrationBrief[];
  current: string | null;
  busy: boolean;
  onPick: (id: string | null) => void;
}) {
  const { t } = useTranslation('evaluation');
  return (
    <HistoryPicker
      value={current}
      className="registration-history"
      fallbackTitle={
        current && !sessions.some((session) => session.id === current)
          ? t('registration.current')
          : undefined
      }
      disabled={busy}
      items={sessions.map((session) => {
        const title = session.files[0] || t('registration.fromChat');
        const date = new Date(session.created_at).toLocaleString(locale(), {
          dateStyle: 'medium',
          timeStyle: 'short',
        });
        return {
          id: session.id,
          title,
          description: `${title} · ${date} · ${session.total}`,
          searchText: [title, ...session.files, date].join(' '),
          detail: (
            <small>
              {date} · {t('registration.historyItemCount', { count: session.total })}
            </small>
          ),
        };
      })}
      labels={{
        history: t('registration.historyButton'),
        current: (title) => t('registration.currentHistory', { title }),
        new: t('registration.new'),
        find: t('registration.findHistory'),
        none: t('registration.noHistoryMatch'),
        empty: t('registration.emptyHistory'),
        count: t('registration.historyCount', { count: sessions.length }),
      }}
      onPick={onPick}
      onNew={() => onPick(null)}
    />
  );
}
