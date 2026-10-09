import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { evaluationsApi, evaluationKeys, type ReferenceCase } from '../../lib/evaluations';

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
  const query = useQuery({
    queryKey: [...evaluationKeys.cases(projectId), reference.id, 'revisions', reference.revision],
    queryFn: () => evaluationsApi.revisions(projectId, reference.id),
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
          {(query.data?.cases ?? []).map((c) => (
            <article key={c.revision}>
              <strong>
                v{c.revision} · {c.title}
              </strong>
              <small>
                {c.updated_by || c.created_by} · {new Date(c.updated_at).toLocaleString()}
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
        </div>
      )}
    </details>
  );
}
