import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { RotateCcw } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { knowledgeApi, type Reached } from '../../lib/knowledge';
import './impact.css';

const ORDER: Reached['how'][] = ['added', 'changed', 'removed', 'depends'];
// What people name first; columns, joins and code lists are the detail under them.
const NAMED: Reached['kind'][] = ['concept', 'relation_type', 'relation', 'metric', 'term'];

/** "새로 지표 6 · 바뀐 컬럼 30": how many of each kind, each way. */
function tally(
  reached: Reached[],
): { how: Reached['how']; kind: Reached['kind']; count: number }[] {
  const counts = new Map<string, number>();
  for (const r of reached)
    counts.set(`${r.how}:${r.kind}`, (counts.get(`${r.how}:${r.kind}`) ?? 0) + 1);
  return [...counts]
    .map(([key, count]) => {
      const [how, kind] = key.split(':') as [Reached['how'], Reached['kind']];
      return { how, kind, count };
    })
    .sort((a, b) => ORDER.indexOf(a.how) - ORDER.indexOf(b.how) || b.count - a.count);
}

/**
 * What one version changed from the one before it, and the change sets it applied (with
 * where they came from). An editor may go back to it: it is published again as the
 * newest version, so going back is in the history too.
 */
export function VersionChanges({
  projectId,
  version,
  current,
  canEdit,
  onRestored,
}: {
  projectId: string;
  version: number;
  current: number;
  canEdit: boolean;
  onRestored: (version: number) => void;
}) {
  const { t } = useTranslation('knowledge');
  const queryClient = useQueryClient();
  const [confirming, setConfirming] = useState(false);
  const [detail, setDetail] = useState(false);
  const changes = useQuery({
    queryKey: ['knowledge-version-changes', projectId, version],
    queryFn: () => knowledgeApi.versionChanges(projectId, version),
    staleTime: Infinity,
  });
  const restore = useMutation({
    mutationFn: () => knowledgeApi.restore(projectId, version),
    onSuccess: (restored) => {
      for (const key of ['knowledge', 'knowledge-versions', 'knowledge-recent']) {
        void queryClient.invalidateQueries({ queryKey: [key, projectId] });
      }
      onRestored(restored.version);
    },
  });
  const data = changes.data;
  return (
    <section className="version-changes" aria-label={t('versions.changes')}>
      {changes.isPending && <span className="activity-dot" aria-hidden="true" />}
      {data && (
        <>
          {data.previous === null && <p className="inspector-note">{t('versions.first')}</p>}
          {data.sources.length > 0 && (
            <div className="version-sources">
              <small>{t('versions.from')}</small>
              <ul>
                {data.sources.map((s) => (
                  <li key={s.id}>
                    {s.title} <small>· {s.author}</small>
                  </li>
                ))}
              </ul>
            </div>
          )}
          <p className="version-origin">
            {data.version.origin.startsWith('restore:')
              ? t('versions.origin.restore', { version: data.version.origin.slice(8) })
              : data.sources.length > 0
                ? t('versions.origin.changes', { count: data.sources.length })
                : t('versions.origin.analysis')}
          </p>
          {data.reached.length === 0 ? (
            <p className="inspector-note">{t('versions.none')}</p>
          ) : (
            <>
              <ul className="impact-reach">
                {tally(data.reached).map((g) => (
                  <li key={`${g.how}:${g.kind}`} data-how={g.how}>
                    <em>{t(`impact.how.${g.how}`)}</em>
                    {t(`impact.kind.${g.kind}`)} {g.count}
                  </li>
                ))}
              </ul>
              <ul className="version-named">
                {data.reached
                  .filter((r) => NAMED.includes(r.kind) && r.how !== 'depends')
                  .slice(0, 12)
                  .map((r) => (
                    <li key={`${r.kind}:${r.id}`} data-how={r.how}>
                      <em>{t(`impact.how.${r.how}`)}</em> {t(`impact.kind.${r.kind}`)} {r.label}
                    </li>
                  ))}
              </ul>
              <button
                type="button"
                className="impact-run"
                aria-expanded={detail}
                onClick={() => setDetail((open) => !open)}
              >
                {detail
                  ? t('versions.lessDetail')
                  : t('versions.moreDetail', { count: data.reached.length })}
              </button>
              {detail && (
                <ul className="impact-reach">
                  {[...data.reached]
                    .sort((a, b) => ORDER.indexOf(a.how) - ORDER.indexOf(b.how))
                    .map((r) => (
                      <li key={`${r.kind}:${r.id}`} data-how={r.how}>
                        <em>{t(`impact.how.${r.how}`)}</em>
                        {t(`impact.kind.${r.kind}`)} {r.label}
                      </li>
                    ))}
                </ul>
              )}
            </>
          )}
        </>
      )}
      {canEdit && version !== current && (
        <div className="version-restore">
          {confirming ? (
            <>
              <p>{t('versions.restoreConfirm', { version, current })}</p>
              <button
                type="button"
                className="draft-button accept"
                disabled={restore.isPending}
                onClick={() => restore.mutate()}
              >
                {t('versions.restoreYes')}
              </button>
              <button type="button" className="draft-button" onClick={() => setConfirming(false)}>
                {t('versions.cancel')}
              </button>
            </>
          ) : (
            <button type="button" className="draft-button" onClick={() => setConfirming(true)}>
              <RotateCcw size={13} aria-hidden="true" />
              {t('versions.restore', { version })}
            </button>
          )}
        </div>
      )}
      {restore.isError && (
        <p className="form-error" role="alert">
          {restore.error.message}
        </p>
      )}
    </section>
  );
}
