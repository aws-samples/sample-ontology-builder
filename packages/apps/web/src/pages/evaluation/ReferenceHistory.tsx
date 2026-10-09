import { useInfiniteQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { evaluationsApi, evaluationKeys, type ReferenceCase } from '../../lib/evaluations';
import { locale } from '../../i18n';

export function ReferenceHistory({
  projectId,
  reference,
  onRestore,
}: {
  projectId: string;
  reference: ReferenceCase;
  onRestore?: (old: ReferenceCase) => void;
}) {
  const { t } = useTranslation('evaluation');
  const [open, setOpen] = useState(false);
  const query = useInfiniteQuery({
    queryKey: [...evaluationKeys.cases(projectId), reference.id, 'revisions', reference.revision],
    queryFn: ({ pageParam }) => evaluationsApi.revisions(projectId, reference.id, pageParam),
    initialPageParam: '',
    getNextPageParam: (page) => page.next ?? undefined,
    enabled: open,
  });
  return (
    <details
      className="reference-history"
      open={open}
      onToggle={(e) => setOpen(e.currentTarget.open)}
    >
      <summary>
        {t('history')} · v{reference.revision}
      </summary>
      {open && (
        <div>
          {query.isError && (
            <p role="alert" className="form-error">
              {query.error.message}
            </p>
          )}
          {(query.data?.pages.flatMap((p) => p.cases) ?? []).map((c) => (
            <article key={c.revision}>
              <strong>
                v{c.revision} · {c.title}
              </strong>
              <small>
                {c.updated_by || c.created_by} · {new Date(c.updated_at).toLocaleString(locale())}
              </small>
              <p>{c.question}</p>
              <ul>
                {c.checks.map((check, i) => (
                  <li key={i}>
                    {t(`types.${check.kind}`)}
                    {check.value && <pre>{check.value}</pre>}
                  </li>
                ))}
              </ul>
              {onRestore && c.revision !== reference.revision && (
                <button type="button" onClick={() => onRestore(c)}>
                  {t('restoreCriteria')}
                </button>
              )}
            </article>
          ))}
          {query.hasNextPage && (
            <button
              type="button"
              disabled={query.isFetchingNextPage}
              onClick={() => void query.fetchNextPage()}
            >
              {t('moreHistory')}
            </button>
          )}
        </div>
      )}
    </details>
  );
}
