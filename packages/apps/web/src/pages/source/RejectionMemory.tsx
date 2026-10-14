import { useInfiniteQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { LoadError } from '../../components/LoadError';
import { request } from '../../lib/api';
import type { components } from '../../lib/api/schema.gen';
import { keys } from '../../lib/query-keys';
import { collectionKeys } from '../../lib/document-collections';

type Rejections = components['schemas']['RejectionList'];
type Rejection = components['schemas']['ReviewRejection'];

export function RejectionMemory({ projectId, canEdit }: { projectId: string; canEdit: boolean }) {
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
  return (
    <>
      <Button variant="secondary" onClick={() => setOpen(true)}>
        {t('rememberedExclusions')}
      </Button>
      <Dialog open={open} title={t('rememberedExclusions')} onClose={() => setOpen(false)}>
        <p>{t('exclusionPremises')}</p>
        <p>{t('forgetExclusionHint')}</p>
        {query.isPending && <p role="status">{t('loadingConnections')}</p>}
        {query.error && <LoadError error={query.error} onRetry={() => void query.refetch()} />}
        <ul className="item-list">
          {query.data?.pages.flatMap((page) =>
            page.items.map((item) => (
              <li key={`${item.scope}:${item.key}`} className="item">
                <div className="item-body">
                  <strong>{item.title}</strong>
                  <p>{item.reason}</p>
                  <small>{item.by}</small>
                  {canEdit && (
                    <Button disabled={forget.isPending} onClick={() => forget.mutate(item)}>
                      {t('forgetExclusion')}
                    </Button>
                  )}
                </div>
              </li>
            )),
          )}
        </ul>
        {query.hasNextPage && (
          <Button disabled={query.isFetchingNextPage} onClick={() => void query.fetchNextPage()}>
            {t('next')}
          </Button>
        )}
        {forget.error && <LoadError error={forget.error} />}
      </Dialog>
    </>
  );
}
