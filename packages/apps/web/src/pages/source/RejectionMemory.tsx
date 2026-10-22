import { useInfiniteQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { EyeOff } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { LoadError } from '../../components/LoadError';
import { request } from '../../lib/api';
import type { components } from '../../lib/api/schema.gen';
import { keys } from '../../lib/query-keys';
import { collectionKeys } from '../../lib/document-collections';
import './rejection-memory.css';

type Rejections = components['schemas']['RejectionList'];
type Rejection = components['schemas']['ReviewRejection'];

export function RejectionMemory({
  projectId,
  canEdit,
  label,
}: {
  projectId: string;
  canEdit: boolean;
  label?: string;
}) {
  const { t } = useTranslation('review');
  const [open, setOpen] = useState(false);
  const client = useQueryClient();
  const root = `/projects/${encodeURIComponent(projectId)}/knowledge/changes/remembered`;
  const query = useInfiniteQuery({
    queryKey: [...keys.knowledge.all(projectId), 'rejections'],
    initialPageParam: '',
    queryFn: ({ pageParam }) =>
      request<Rejections>(`${root}?after=${encodeURIComponent(pageParam)}`),
    getNextPageParam: (page) => page.next ?? undefined,
    enabled: open,
    retry: false,
  });
  const forget = useMutation({
    mutationFn: (item: Rejection) =>
      request(`${root}/reopen`, {
        method: 'POST',
        body: JSON.stringify({ scope: item.scope, key: item.key, change_id: item.change_id }),
      }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: keys.knowledge.all(projectId) });
      void client.invalidateQueries({ queryKey: collectionKeys.all(projectId) });
    },
  });
  const items = query.data?.pages.flatMap((page) => page.items) ?? [];
  return (
    <>
      <button
        type="button"
        className="knowledge-version-changes"
        title={t('rememberedExclusionsHint')}
        aria-label={label ? t('rememberedExclusions') : undefined}
        onClick={() => setOpen(true)}
      >
        <EyeOff size={14} aria-hidden="true" />
        {label ?? t('rememberedExclusions')}
      </button>
      <Dialog
        open={open}
        title={t('rememberedExclusions')}
        onClose={() => setOpen(false)}
        className="rejection-memory-dialog"
      >
        <div className="rejection-memory-content">
          <p className="rejection-memory-intro">{t('rememberedExclusionsHint')}</p>
          {query.isPending && <p role="status">{t('loading', { ns: 'common' })}</p>}
          {query.error && <LoadError error={query.error} onRetry={() => void query.refetch()} />}
          {query.isSuccess && !items.length && !query.hasNextPage && (
            <div className="rejection-memory-empty" role="status">
              <EyeOff size={24} aria-hidden="true" />
              <strong>{t('hiddenProposalsEmpty')}</strong>
              <p>{t('hiddenProposalsEmptyHint')}</p>
            </div>
          )}
          {!!items.length && (
            <ul className="rejection-memory-list">
              {items.map((item) => (
                <li key={`${item.scope}:${item.key}`}>
                  <div>
                    <strong>{item.title}</strong>
                    <p>{item.reason}</p>
                    <small>{item.by}</small>
                  </div>
                  {canEdit && (
                    <Button
                      variant="secondary"
                      disabled={forget.isPending}
                      onClick={() => forget.mutate(item)}
                    >
                      {t('forgetExclusion')}
                    </Button>
                  )}
                </li>
              ))}
            </ul>
          )}
          {query.hasNextPage && (
            <Button disabled={query.isFetchingNextPage} onClick={() => void query.fetchNextPage()}>
              {t('next')}
            </Button>
          )}
          {forget.error && <LoadError error={forget.error} />}
          <details className="rejection-memory-help">
            <summary>{t('hiddenProposalsHelp')}</summary>
            <p>{t('exclusionPremises')}</p>
            <p>{t('forgetExclusionHint')}</p>
          </details>
        </div>
      </Dialog>
    </>
  );
}
