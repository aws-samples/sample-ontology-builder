import { keys } from '../../lib/query-keys';
import { useEffect, useId, useLayoutEffect, useState } from 'react';
import { useInfiniteQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { ChevronDown, ChevronRight, LoaderCircle } from 'lucide-react';
import { request } from '../../lib/api';
import type { Decision } from '../../lib/decision-display';
import { LoadError } from '../../components/LoadError';
import { isAccessError } from '../../lib/query-access';

/** A group is navigation only. Its representative remains an individual decision. */
export function individualDecision(decision: Decision): Decision {
  return { ...decision, group: undefined };
}

export function DecisionGroup({
  projectId,
  decision,
  title,
  category,
  selectedId,
  reviewState,
  search,
  initialExpanded,
  receivedAt,
  disabled,
  present,
  onSelect,
  onRefresh,
  onAccessError,
}: {
  projectId: string;
  decision: Decision;
  title: string;
  category: string;
  selectedId?: string;
  reviewState: string;
  search: string;
  initialExpanded: boolean;
  receivedAt: number;
  disabled: boolean;
  present: (item: Decision) => { title: string; subject: string };
  onSelect: (item: Decision) => void;
  onRefresh: (items: Decision[]) => void;
  onAccessError: (error: Error) => void;
}) {
  const { t } = useTranslation('review');
  const [expanded, setExpanded] = useState(initialExpanded);
  const regionId = useId();
  const group = decision.group!;
  const query = useInfiniteQuery({
    queryKey: keys.decisions(projectId, 'group-members', group.id, reviewState, search),
    initialPageParam: 0,
    initialData: group.preview ? { pages: [group.preview], pageParams: [0] } : undefined,
    initialDataUpdatedAt: receivedAt,
    meta: { discardOnAccessChange: true },
    queryFn: ({ pageParam, signal }) =>
      request<{ items: Decision[]; total: number; next: number | null }>(
        `/projects/${projectId}/knowledge/decisions?limit=20&offset=${pageParam}&include_deferred=true&group=${encodeURIComponent(group.id)}&review_state=${reviewState}&search=${encodeURIComponent(search)}`,
        { signal },
      ),
    getNextPageParam: (last) => last.next ?? undefined,
    enabled: expanded,
    staleTime: 15_000,
    retry: false,
  });
  useEffect(() => {
    if (query.data && !isAccessError(query.error))
      onRefresh(query.data.pages.flatMap((page) => page.items));
  }, [query.data, query.error, onRefresh]);
  useLayoutEffect(() => {
    if (isAccessError(query.error)) onAccessError(query.error);
  }, [query.error, onAccessError]);
  if (isAccessError(query.error))
    return (
      <li>
        <LoadError error={query.error} onRetry={() => void query.refetch()} />
      </li>
    );
  const items = query.data?.pages.flatMap((page) => page.items) ?? [individualDecision(decision)];
  const active = items.some((item) => item.id === selectedId);
  return (
    <li className="decision-group" data-active={active || undefined}>
      <button
        type="button"
        className="decision-group-toggle"
        disabled={disabled}
        aria-expanded={expanded}
        aria-controls={regionId}
        title={title}
        onClick={() => {
          setExpanded(!expanded);
        }}
      >
        <ChevronDown size={15} aria-hidden="true" />
        <span className="decision-row-copy">
          <span className="decision-row-category">{category}</span>
          <strong>{title}</strong>
        </span>
        <span className="decision-group-count">{group.count}</span>
      </button>
      <div id={regionId} hidden={!expanded} className="decision-group-content">
        <ul
          className="decision-group-members"
          aria-label={t('worklist.groupItems', { name: title })}
          aria-busy={query.isFetching || undefined}
        >
          {items.map((item) => {
            const shown = present(item);
            return (
              <li key={item.id}>
                <button
                  type="button"
                  disabled={disabled}
                  aria-label={`${shown.title} · ${t(`worklist.${item.state}`)}`}
                  aria-current={selectedId === item.id ? 'true' : undefined}
                  title={shown.title}
                  onClick={() => onSelect(item)}
                >
                  <span className="decision-state-dot" data-state={item.state} />
                  <span className="decision-row-copy">
                    <strong>{shown.subject}</strong>
                    <small>
                      {t(`worklist.${item.state}`)}
                      {item.assignee ? ` · ${item.assignee}` : ''}
                    </small>
                  </span>
                  <ChevronRight size={12} aria-hidden="true" />
                </button>
              </li>
            );
          })}
        </ul>
        {query.isPending && (
          <div className="decision-group-loading" role="status">
            <LoaderCircle size={12} className="spin" aria-hidden="true" />
            {t('worklist.loadingGroup')}
          </div>
        )}
        {query.isError && <LoadError error={query.error} onRetry={() => void query.refetch()} />}
        {query.hasNextPage && (
          <button
            type="button"
            className="decision-group-more"
            disabled={query.isFetching || disabled}
            onClick={() => void query.fetchNextPage()}
          >
            {query.isFetchingNextPage && (
              <LoaderCircle size={12} className="spin" aria-hidden="true" />
            )}
            {t('worklist.moreInGroup', {
              count: Math.max(0, (query.data?.pages[0].total ?? group.count) - items.length),
            })}
          </button>
        )}
      </div>
    </li>
  );
}
