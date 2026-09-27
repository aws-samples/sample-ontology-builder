import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { RotateCcw } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { knowledgeApi, type Reached } from '../../lib/knowledge';
import './impact.css';

const ORDER: Reached['how'][] = ['added', 'changed', 'removed', 'depends'];
// What people name first; columns, joins and code lists are the detail under them.
const NAMED: Reached['kind'][] = ['concept', 'relation_type', 'metric', 'term'];
const NAMES = 8;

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
  // A candidate never was the knowledge: an operator promotes it, no one restores it.
  const published = (data?.version.status ?? 'published') === 'published';
  const origin = !data
    ? ''
    : data.version.origin.startsWith('restore:')
      ? t('versions.origin.restore', { version: data.version.origin.slice(8) })
      : data.sources.length > 0
        ? t('versions.origin.changes', { count: data.sources.length })
        : data.previous === null
          ? t('versions.first')
          : t('versions.origin.analysis');
  // Named things, a line per kind and way: "새 개념 14 · 광고 캠페인 · 이벤트 … 외 4".
  const groups = data
    ? tally(data.reached)
        .filter((g) => NAMED.includes(g.kind) && g.how !== 'depends')
        .map((g) => ({
          ...g,
          names: data.reached
            .filter((r) => r.kind === g.kind && r.how === g.how)
            .map((r) => r.label),
        }))
    : [];
  return (
    <section className="version-changes" aria-label={t('versions.changes')}>
      <header className="version-summary">
        <strong>v{version}</strong>
        {changes.isPending ? (
          <span className="activity-dot" aria-hidden="true" />
        ) : (
          <span>{origin}</span>
        )}
        {data && data.reached.length > 0 && (
          <span className="version-total">
            {t('versions.total', { count: data.reached.length })}
          </span>
        )}
        <span className="version-actions">
          {data && data.reached.length > 0 && (
            <button
              type="button"
              className="impact-run"
              aria-expanded={detail}
              onClick={() => setDetail((open) => !open)}
            >
              {detail ? t('versions.lessDetail') : t('versions.moreDetail')}
            </button>
          )}
          {canEdit && version !== current && !confirming && published && (
            <button type="button" className="impact-run" onClick={() => setConfirming(true)}>
              <RotateCcw size={12} aria-hidden="true" />
              {t('versions.restore', { version })}
            </button>
          )}
        </span>
      </header>
      {confirming && (
        <div className="version-restore">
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
        </div>
      )}
      {data && data.sources.length > 0 && (
        <p className="version-sources">
          {data.sources.map((s) => `${s.title} (${s.author})`).join(' · ')}
        </p>
      )}
      {data && data.reached.length === 0 && <p className="inspector-note">{t('versions.none')}</p>}
      {data && data.reached.length > 0 && (
        <>
          <ul className="impact-reach">
            {tally(data.reached).map((g) => (
              <li key={`${g.how}:${g.kind}`} data-how={g.how}>
                <em>{t(`impact.how.${g.how}`)}</em>
                {t(`impact.kind.${g.kind}`)} {g.count}
              </li>
            ))}
          </ul>
          {groups.length > 0 && (
            <dl className="version-groups">
              {groups.map((g) => (
                <div key={`${g.how}:${g.kind}`} data-how={g.how}>
                  <dt>
                    <em>{t(`impact.how.${g.how}`)}</em> {t(`impact.kind.${g.kind}`)}
                  </dt>
                  <dd>
                    {g.names.slice(0, NAMES).join(' · ')}
                    {g.names.length > NAMES && (
                      <small> {t('versions.others', { count: g.names.length - NAMES })}</small>
                    )}
                  </dd>
                </div>
              ))}
            </dl>
          )}
          {detail && (
            <ul className="impact-reach version-detail">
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
      {restore.isError && (
        <p className="form-error" role="alert">
          {restore.error.message}
        </p>
      )}
    </section>
  );
}
