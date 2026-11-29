import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { LanguageStatus } from '../../components/LanguageStatus';
import { LoadError } from '../../components/LoadError';
import { documentsApi } from '../../lib/documents';
import type { KnowledgeLanguage } from '../../lib/knowledge';
import { keys } from '../../lib/query-keys';

/**
 * What the project's other languages hold of its documents (how many miss their words in
 * each) and, for an editor, filling them again: one line beside the documents' tools, as
 * the knowledge's is beside its own.
 */
export function DocumentLanguageStatus({
  projectId,
  canEdit,
}: {
  projectId: string;
  canEdit: boolean;
}) {
  const { t } = useTranslation(['documents', 'knowledge']);
  const client = useQueryClient();
  const retry = useMutation<null, Error, string | null>({
    mutationFn: () => documentsApi.translate(projectId),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.documentTranslations(projectId) }),
  });
  const watchAfter = retry.isSuccess ? retry.variables : undefined;
  const found = useQuery({
    queryKey: keys.documentTranslations(projectId),
    queryFn: () => documentsApi.translations(projectId),
    retry: false,
    staleTime: 60_000,
    refetchInterval: (query) => {
      if (watchAfter === undefined) return false;
      const last = query.state.data?.last;
      return last && last.at !== watchAfter && !last.more ? false : 3000;
    },
  });
  const data = found.data;
  // A project of one language (or an older API) has no other language to say.
  if (!data?.languages || data.languages.length < 2 || !data.counts) {
    return found.isError ? (
      <LoadError error={found.error} onRetry={() => void found.refetch()} compact />
    ) : null;
  }
  const missing = Object.values(data.counts).reduce((n, c) => n + c.missing, 0);
  const waiting =
    retry.isPending ||
    (retry.isSuccess && (!data.last || data.last.at === retry.variables || data.last.more));
  return (
    <LanguageStatus
      label={t('languages.status')}
      counts={data.counts}
      said={(lang, c) => {
        const language = t(`knowledge:languages.${lang as KnowledgeLanguage}`);
        return c.missing
          ? t('languages.missingCount', { language, count: c.missing })
          : t('languages.complete', { language });
      }}
      waiting={waiting}
      canRetry={canEdit}
      retryLabel={waiting ? t('languages.started') : t('languages.retry')}
      onRetry={() => retry.mutate(data.last?.at ?? null)}
      note={
        data.last?.failed ? (
          <span className="missing">{t('languages.lastFailed', { count: data.last.failed })}</span>
        ) : null
      }
    >
      {retry.isSuccess && !waiting && missing > 0 && (
        <span className="missing">{t('languages.incomplete', { count: missing })}</span>
      )}
      {retry.isError && <LoadError error={retry.error} compact />}
    </LanguageStatus>
  );
}
