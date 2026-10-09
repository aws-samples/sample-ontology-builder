import { useQuery } from '@tanstack/react-query';
import { AlertTriangle, CheckCircle2, Radar } from 'lucide-react';
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { knowledgeApi, type Change, type Impact, type Reread } from '../../lib/knowledge';
import './impact.css';
import { keys } from '../../lib/query-keys';

const SHOWN_REACH = 8;
const SHOWN_QUESTIONS = 5;

function Compared({ reading }: { reading: Reread }) {
  const { t } = useTranslation('knowledge');
  const compared = reading.compared;
  if (!compared) return null;
  if (compared.error) return <small className="impact-error">{compared.error}</small>;
  if (compared.same) return <small className="impact-same">{t('impact.sameResult')}</small>;
  const first = (rows: (string | null)[][]) => rows[0]?.map((v) => v ?? '—').join(' · ') ?? '—';
  return (
    <small className="impact-diff">
      {first(compared.before)} <span aria-hidden="true">→</span> {first(compared.after)}
    </small>
  );
}

/**
 * What a change would do, shown before it is applied: what it reaches in the knowledge,
 * and which questions people asked would be answered differently, or no longer. The SQL
 * is compared at once; results are run and compared when asked. A confirmed question
 * that would change holds applying until the person says it is meant.
 */
export function ImpactView({
  projectId,
  changes,
  applies = [],
  onAllowed,
  onRead,
}: {
  projectId: string;
  changes: Change[];
  /** Waiting change sets applied with them. */
  applies?: string[];
  /** Told whether applying may go ahead: known safe, or the person said it is meant. */
  onAllowed?: (allowed: boolean) => void;
  /** Told the impact read, so an apply can name the reading it was allowed on. */
  onRead?: (impact: Impact) => void;
}) {
  const { t } = useTranslation('knowledge');
  const { t: tr } = useTranslation('review');
  const [run, setRun] = useState(false);
  const [consent, setConsent] = useState<string | null>(null);
  const [shown, setShown] = useState(SHOWN_QUESTIONS);
  const impact = useQuery({
    queryKey: keys.knowledge.impact(projectId, changes, applies, run),
    queryFn: () => knowledgeApi.impact(projectId, { changes, applies, run }),
    staleTime: 60_000,
    retry: false,
  });
  const data: Impact | undefined = impact.data;
  const identity = JSON.stringify([changes, applies, data?.base_version, data?.impact_token]);
  const meant = consent === identity;
  const baseline = data ? (data.confirmed_read ?? data.questions_read) > 0 : false;
  const conflicts = data?.conflicts ?? [];
  const allowed = data ? conflicts.length === 0 && ((data.safe && baseline) || meant) : false;
  useEffect(() => onAllowed?.(allowed), [allowed, onAllowed]);
  useEffect(() => {
    if (data) onRead?.(data);
  }, [data, onRead]);

  if (impact.isPending) {
    return (
      <div className="impact" role="status">
        <span className="activity-dot" aria-hidden="true" />
        {t('impact.reading')}
      </div>
    );
  }
  if (impact.isError) {
    return (
      <div className="impact" role="alert">
        <AlertTriangle size={14} aria-hidden="true" />
        {impact.error.message}
      </div>
    );
  }
  const { counts } = data!;
  const differing = data!.differing.slice(0, shown);
  const unchecked = data!.differing.some((r) => r.how === 'changes' && !r.compared);
  return (
    <div className="impact" data-safe={data!.safe}>
      <p className="impact-head">
        <Radar size={14} aria-hidden="true" />
        {t('impact.title', { version: data!.base_version + 1 })}
      </p>
      {data!.reached_total > 0 && (
        <ul className="impact-reach" aria-label={t('impact.reach')}>
          {data!.reached.slice(0, SHOWN_REACH).map((r) => (
            <li
              key={`${r.kind}:${r.id}`}
              data-how={r.how}
              title={r.through && t('impact.through', { through: r.through })}
            >
              <em>{t(`impact.how.${r.how}`)}</em>
              {t(`impact.kind.${r.kind}`)} {r.label}
            </li>
          ))}
          {data!.reached_total > SHOWN_REACH && (
            <li className="impact-more">
              {t('impact.more', { count: data!.reached_total - SHOWN_REACH })}
            </li>
          )}
        </ul>
      )}
      <p className="impact-questions">
        {t('impact.questions', {
          read: data!.questions_read,
          same: counts.same,
          changes: counts.changes,
          breaks: counts.breaks,
          mends: counts.mends,
        })}
      </p>
      <p className="impact-coverage">
        {tr('coverage', {
          plans: data!.questions_read,
          confirmed: data!.confirmed_read ?? data!.questions_read,
          compared:
            data!.results_compared ??
            data!.differing.filter((r) => r.compared?.same != null).length,
        })}
      </p>
      {!baseline && <p className="impact-error">{tr('noBaseline')}</p>}
      {(data!.results_unchecked ?? 0) > 0 && (
        <p className="field-hint">{tr('unchecked', { count: data!.results_unchecked })}</p>
      )}
      {differing.length > 0 && (
        <ul className="impact-differing">
          {differing.map((r) => (
            <li key={r.question_id} data-how={r.how}>
              <span>
                {r.confirmed && <b className="impact-confirmed">{t('impact.confirmed')}</b>}
                <em>{t(`impact.question.${r.how}`)}</em> {r.question}
              </span>
              {r.how === 'breaks' ? (
                <small className="impact-error">{r.error}</small>
              ) : (
                <Compared reading={r} />
              )}
            </li>
          ))}
        </ul>
      )}
      {data!.differing.length > shown && (
        <button
          type="button"
          className="impact-run"
          onClick={() => setShown((count) => count + SHOWN_QUESTIONS)}
        >
          {tr('more', { count: data!.differing.length - shown })}
        </button>
      )}
      {unchecked && !run && (
        <button type="button" className="impact-run" onClick={() => setRun(true)}>
          {t('impact.compare')}
        </button>
      )}
      {conflicts.length > 0 ? (
        <div className="form-error" role="alert">
          <p>{tr('conflicts')}</p>
          <ul>
            {conflicts.map((c) => (
              <li key={c.target}>{c.target}</li>
            ))}
          </ul>
        </div>
      ) : data!.safe && baseline ? (
        <p className="impact-verdict">
          <CheckCircle2 size={14} aria-hidden="true" />
          {tr('measured')}
        </p>
      ) : (
        <label className="impact-verdict" data-warn>
          <input
            type="checkbox"
            checked={meant}
            onChange={(e) => setConsent(e.target.checked ? identity : null)}
          />
          <AlertTriangle size={14} aria-hidden="true" />
          {tr('acknowledge')}
        </label>
      )}
      <p className="field-hint">{tr('noProof')}</p>
    </div>
  );
}
