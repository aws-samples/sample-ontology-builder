import { History } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { HistoryPicker } from '../../components/HistoryPicker';
import { locale } from '../../i18n';
import type { KnowledgeVersion } from '../../lib/knowledge';

export function KnowledgeVersionPicker({
  versions,
  current,
  active,
  onPick,
}: {
  versions: KnowledgeVersion[];
  current: number;
  active?: number;
  onPick: (version: number) => void;
}) {
  const { t } = useTranslation('concepts');
  return (
    <HistoryPicker
      className="knowledge-version"
      value={String(current)}
      fallbackTitle={t('view.versionShort', { version: current })}
      icon={<History size={15} aria-hidden="true" />}
      labels={{
        history: t('view.versionPick'),
        current: (title) => `${t('view.versionPick')}: ${title}`,
        find: t('view.versionFind'),
        none: t('view.versionNone'),
        empty: t('view.versionNone'),
        count: t('view.versionCount', { count: versions.length }),
      }}
      items={versions.map((version) => {
        const applied = version.applied === 'automatic' ? t('view.automatic') : t('view.approved');
        const date = new Intl.DateTimeFormat(locale(), {
          dateStyle: 'medium',
          timeStyle: 'short',
        }).format(new Date(version.created_at));
        const state = [
          ...(version.version === active ? [t('view.current')] : []),
          ...(version.status === 'candidate' || version.status === 'discarded'
            ? [t(`view.${version.status}`)]
            : []),
        ];
        const description = [
          t('view.version', { version: version.version, applied, date }),
          ...state,
        ].join(' · ');
        return {
          id: String(version.version),
          title: [t('view.versionShort', { version: version.version }), ...state].join(' · '),
          description,
          searchText: description,
          detail: (
            <small>
              {applied} · {date}
            </small>
          ),
        };
      })}
      onPick={(id) => onPick(Number(id))}
    />
  );
}
