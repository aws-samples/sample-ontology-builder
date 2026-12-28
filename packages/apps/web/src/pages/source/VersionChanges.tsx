import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, RotateCcw, X } from 'lucide-react';
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  knowledgeApi,
  type Change,
  type KnowledgeSnapshot,
  type Reached,
  type ReviewedImpact,
} from '../../lib/knowledge';
import { ImpactView } from './ImpactView';
import { locale } from '../../i18n';
import './impact.css';
import { keys } from '../../lib/query-keys';
import { KnowledgeLoader } from '../../components/KnowledgeLoader';
import { LoadError } from '../../components/LoadError';
import { VersionChangeList, type ChangeFilter } from './VersionChangeList';
import { changeLabels } from './version-change-labels';
import { RepublishCandidate } from './RepublishCandidate';

const ORDER: Reached['how'][] = ['added', 'changed', 'removed', 'depends'];
// What people name first; columns, joins and code lists are the detail under them.
const NAMED: Reached['kind'][] = ['concept', 'relation_type', 'metric', 'term'];
const NAMES = 4;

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

/** What a candidate's review decides: it becomes the knowledge, or it is set aside. */
type Decision = 'promote' | 'discard';
// A candidate is read as it is: no changes beside it.
const NO_CHANGES: Change[] = [];

const when = (at: string) =>
  new Intl.DateTimeFormat(locale(), { dateStyle: 'medium', timeStyle: 'short' }).format(
    new Date(at),
  );

/**
 * What one version changed from the one before it, and the change sets it applied (with
 * where they came from). An editor may go back to it: it is published again as the
 * newest version, so going back is in the history too. A candidate waiting for review is
 * read against the active version, what applying it would change, and an editor applies
 * it (it becomes the active version) or discards it, each with a reason kept beside it.
 */
export function VersionChanges({
  projectId,
  version,
  current,
  canEdit,
  onSettled,
  snapshot,
}: {
  projectId: string;
  version: number;
  current: number;
  canEdit: boolean;
  /** The snapshot of this version, used only to resolve readable names. */
  snapshot?: KnowledgeSnapshot;
  /** The active version moved (gone back, a candidate applied) or the candidate was set
   * aside: what was looked at is done with. */
  onSettled: (active: number) => void;
}) {
  const { t } = useTranslation('knowledge');
  const language = locale();
  const queryClient = useQueryClient();
  const [confirming, setConfirming] = useState(false);
  const [deciding, setDeciding] = useState<Decision | null>(null);
  const [reason, setReason] = useState('');
  const [detail, setDetail] = useState(false);
  const [filter, setFilter] = useState<ChangeFilter>({ kind: 'all', how: 'all' });
  const changes = useQuery({
    queryKey: keys.knowledge.versionChanges(projectId, version),
    queryFn: () => knowledgeApi.versionChanges(projectId, version),
    staleTime: Infinity,
  });
  const settled = (active: number) => {
    void queryClient.invalidateQueries({ queryKey: keys.knowledge.all(projectId) });
    onSettled(active);
  };
  const restore = useMutation({
    mutationFn: () => knowledgeApi.restore(projectId, version),
    onSuccess: (restored) => settled(restored.version),
  });
  // Promoting goes on the impact read of it, as an apply does (ImpactView).
  const [reading, setReading] = useState<ReviewedImpact | null>(null);
  const [allowed, setAllowed] = useState(false);
  const decide = useMutation({
    mutationFn: (action: Decision) => {
      const why = reason.trim() || t(`versions.${action}Reason`);
      return action === 'promote'
        ? knowledgeApi.promote(projectId, version, why, reading!)
        : knowledgeApi.discard(projectId, version, why);
    },
    onSuccess: (decidedOn, action) => settled(action === 'promote' ? decidedOn.version : current),
  });
  const labelFor = useMemo(
    () => changeLabels(snapshot, changes.data?.reached ?? [], language),
    [snapshot, changes.data?.reached, language],
  );
  if (changes.isPending)
    return (
      <div className="version-changes-state" aria-busy="true">
        <KnowledgeLoader label={t('versions.loading')} />
      </div>
    );
  if (changes.isError && !changes.data)
    return (
      <div className="version-changes-state">
        <LoadError error={changes.error} onRetry={() => void changes.refetch()} />
      </div>
    );
  const data = changes.data;
  const status = data?.version.status ?? 'published';
  // A candidate never was the knowledge: it is applied or discarded, not gone back to.
  const published = status === 'published';
  const candidate = status === 'candidate';
  const origin = !data
    ? ''
    : candidate && data.previous !== null
      ? t('versions.origin.candidate', { current: data.previous })
      : data.version.origin.startsWith('restore:')
        ? t('versions.origin.restore', { version: data.version.origin.slice(8) })
        : data.sources.length > 0
          ? t('versions.origin.changes', { count: data.sources.length })
          : data.previous === null
            ? t('versions.first')
            : t('versions.origin.analysis');
  // The last time it was applied or discarded, in a line.
  const last = data?.version.decisions?.at(-1);
  const decision = last
    ? t(`versions.decided.${last.action}`, { at: when(last.at), reason: last.reason })
    : null;
  const open = (action: Decision) => {
    decide.reset();
    setReason(t(`versions.${action}Reason`));
    setDeciding(action);
  };
  // Named things, a line per kind and way: "새 개념 14 · 광고 캠페인 · 이벤트 … 외 4".
  const groups = data
    ? tally(data.reached)
        .filter((g) => NAMED.includes(g.kind) && g.how !== 'depends')
        .map((g) => ({
          ...g,
          names: data.reached
            .filter((r) => r.kind === g.kind && r.how === g.how)
            .map((r) => labelFor(r).title),
        }))
    : [];
  return (
    <section className="version-changes" data-status={status} aria-label={t('versions.changes')}>
      <header className="version-summary">
        <strong>v{version}</strong>
        {status !== 'published' && (
          <span className="version-state" data-status={status}>
            {t(`versions.status.${status}`)}
          </span>
        )}
        <span>
          {origin}
          {data && data.reached.length > 0 && (
            <span className="version-total">
              {t('versions.total', { count: data.reached.length })}
            </span>
          )}
        </span>
        <span className="version-actions">
          {data && data.reached.length > 0 && (
            <button
              type="button"
              className="impact-run"
              aria-expanded={detail}
              onClick={() => {
                setFilter({ kind: 'all', how: 'all' });
                setDetail((open) => !open);
              }}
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
          {canEdit && candidate && !deciding && (
            <>
              <button type="button" className="draft-button accept" onClick={() => open('promote')}>
                <Check size={12} aria-hidden="true" />
                {t('versions.promote')}
              </button>
              <button type="button" className="draft-button reject" onClick={() => open('discard')}>
                <X size={12} aria-hidden="true" />
                {t('versions.discard')}
              </button>
            </>
          )}
        </span>
      </header>
      {decision && <p className="version-decision">{decision}</p>}
      {canEdit && (
        <RepublishCandidate
          projectId={projectId}
          version={version}
          current={current}
          candidate={candidate}
        />
      )}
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
      {deciding && (
        <form
          className="version-restore version-decide"
          data-action={deciding}
          onSubmit={(event) => {
            event.preventDefault();
            decide.mutate(deciding);
          }}
        >
          <p>{t(`versions.${deciding}Confirm`, { version, current })}</p>
          {deciding === 'promote' && (
            <ImpactView
              projectId={projectId}
              changes={NO_CHANGES}
              candidate={version}
              onAllowed={setAllowed}
              onRead={setReading}
            />
          )}
          <label className="field version-reason">
            {t('versions.reason')}
            <input
              value={reason}
              maxLength={500}
              onChange={(event) => setReason(event.target.value)}
            />
          </label>
          <button
            type="submit"
            className={`draft-button ${deciding === 'promote' ? 'accept' : 'reject'}`}
            disabled={decide.isPending || (deciding === 'promote' && (!allowed || !reading))}
          >
            {t(`versions.${deciding}Yes`, { version })}
          </button>
          <button type="button" className="draft-button" onClick={() => setDeciding(null)}>
            {t('versions.cancel')}
          </button>
        </form>
      )}
      {data && data.sources.length > 0 && (
        <p className="version-sources">
          {data.sources.map((s) => `${s.title} (${s.author})`).join(' · ')}
        </p>
      )}
      {data && data.reached.length === 0 && <p className="inspector-note">{t('versions.none')}</p>}
      {data && data.reached.length > 0 && (
        <>
          {!detail && (
            <ul className="impact-reach">
              {tally(data.reached).map((g) => (
                <li key={`${g.how}:${g.kind}`} data-how={g.how}>
                  <button
                    type="button"
                    aria-label={t('versions.browser.openKind', {
                      kind: t(`impact.kind.${g.kind}`),
                      how: t(`impact.how.${g.how}`),
                      count: g.count,
                    })}
                    onClick={() => {
                      setFilter({ kind: g.kind, how: g.how });
                      setDetail(true);
                    }}
                  >
                    <em>{t(`impact.how.${g.how}`)}</em>
                    {t(`impact.kind.${g.kind}`)} {g.count}
                  </button>
                </li>
              ))}
            </ul>
          )}
          {!detail && groups.length > 0 && (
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
            <VersionChangeList
              key={`${filter.kind}:${filter.how}`}
              items={data.reached}
              labelFor={labelFor}
              initial={filter}
            />
          )}
        </>
      )}
      {changes.isError && (
        <LoadError error={changes.error} onRetry={() => void changes.refetch()} compact />
      )}
      {restore.isError && (
        <p className="form-error" role="alert">
          {restore.error.message}
        </p>
      )}
      {decide.isError && (
        <p className="form-error" role="alert">
          {decide.error.message}
        </p>
      )}
    </section>
  );
}
