import { useQuery } from '@tanstack/react-query';
import { AlertTriangle, CheckCircle2, Radar } from 'lucide-react';
import { motion } from 'motion/react';
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { locale } from '../../i18n';
import { jobError } from '../../lib/jobs';
import {
  knowledgeApi,
  type Change,
  type Impact,
  type ReviewedImpact,
  type Reread,
} from '../../lib/knowledge';
import './impact.css';
import { keys } from '../../lib/query-keys';
import { evaluationKeys, evaluationsApi } from '../../lib/evaluations';
import { EvaluationDialog } from '../evaluation/EvaluationDialog';
import { useRealtimeQuery } from '../../lib/useRealtime';
import { liveInterval } from '../../lib/realtime';

const SHOWN_REACH = 8;
const SHOWN_QUESTIONS = 5;
const RESULT_GROUPS = ['same', 'differs', 'unchecked', 'breaks'] as const;

function Compared({ reading }: { reading: Reread }) {
  const { t } = useTranslation('knowledge');
  const compared = reading.compared;
  if (!compared) return null;
  if (compared.error) return <small className="impact-error">{jobError(compared.error)}</small>;
  if (compared.same) return <small className="impact-same">{t('impact.sameResult')}</small>;
  const first = (rows: (string | null)[][]) => rows[0]?.map((v) => v ?? '-').join(' · ') ?? '-';
  return (
    <small className="impact-diff">
      {first(compared.before)} <span aria-hidden="true">→</span> {first(compared.after)}
    </small>
  );
}

const firstRow = (rows: (string | null)[][]) => rows[0]?.map((v) => v ?? '-').join(' · ') ?? '-';

/** How much a one-figure answer moves, as a share of what it was ("−3.6%"). */
function delta(before: (string | null)[][], after: (string | null)[][]): string {
  if (before.length !== 1 || after.length !== 1 || before[0].length !== 1) return '';
  const [was, now] = [Number(before[0][0]), Number(after[0]?.[0])];
  if (!Number.isFinite(was) || !Number.isFinite(now) || was === 0) return '';
  const share = ((now - was) / Math.abs(was)) * 100;
  return `${share > 0 ? '+' : '−'}${Math.abs(share).toFixed(Math.abs(share) < 10 || Math.abs(share) >= 99.5 ? 1 : 0)}%`;
}

/** The answer of the question a fix is made from, before and after it. */
function FocusAnswer({ reading }: { reading: Reread }) {
  const { t } = useTranslation('knowledge');
  const compared = reading.compared;
  const said =
    reading.how === 'breaks'
      ? t('impact.focus.breaks')
      : reading.how === 'same'
        ? t('impact.focus.same')
        : !compared || compared.same == null
          ? t('impact.focus.unchecked')
          : compared.same
            ? t('impact.focus.sameResult')
            : null;
  return (
    <section className="impact-focus" data-how={reading.how} aria-label={t('impact.focus.title')}>
      <strong>{t('impact.focus.title')}</strong>
      {said ? (
        <p>{said}</p>
      ) : (
        <p className="impact-focus-figures">
          <s>{firstRow(compared!.before)}</s>
          <span aria-hidden="true">→</span>
          <motion.b
            key={firstRow(compared!.after)}
            initial={{ opacity: 0, y: 6, filter: 'blur(3px)' }}
            animate={{ opacity: 1, y: 0, filter: 'blur(0px)' }}
            transition={{ type: 'spring', stiffness: 240, damping: 24 }}
          >
            {firstRow(compared!.after)}
          </motion.b>
          {delta(compared!.before, compared!.after) && (
            <span className="impact-focus-delta">{delta(compared!.before, compared!.after)}</span>
          )}
        </p>
      )}
      {reading.how === 'breaks' && reading.error && (
        <small className="impact-error">{jobError(reading.error)}</small>
      )}
    </section>
  );
}

/**
 * What a change would do, shown before it is applied: what it reaches in the knowledge,
 * and which questions people asked would be answered differently, or no longer. The SQL
 * is compared at once, and the results of the questions whose SQL differs are run and
 * compared from the start, confirmed questions first. Those not counted in time can be
 * read again. A confirmed question that would change holds applying until the person
 * says it is meant.
 */
export function ImpactView({
  projectId,
  changes,
  applies = [],
  candidate,
  focus,
  onAllowed,
  onRead,
}: {
  projectId: string;
  changes: Change[];
  /** Waiting change sets applied with them. */
  applies?: string[];
  /** A candidate version read as it is, instead of changes (promoting it). */
  candidate?: number;
  /** The question the changes are made from (a fix): read first, its answer shown. */
  focus?: string;
  /** Told whether applying may go ahead: known safe, or the person said it is meant. */
  onAllowed?: (allowed: boolean) => void;
  /** Told the impact read, so an apply can name the reading it was allowed on. */
  onRead?: (impact: ReviewedImpact) => void;
}) {
  const { t } = useTranslation('knowledge');
  const { t: tr } = useTranslation('review');
  const [consent, setConsent] = useState<string | null>(null);
  const [shown, setShown] = useState(SHOWN_QUESTIONS);
  const [reviewingEvaluation, setReviewingEvaluation] = useState(false);
  const impact = useQuery({
    queryKey: keys.knowledge.impact(projectId, changes, applies, true, candidate, focus),
    queryFn: () =>
      knowledgeApi.impact(projectId, {
        changes,
        applies,
        run: true,
        ...(candidate != null ? { candidate } : {}),
        ...(focus ? { focus } : {}),
      }),
    staleTime: 60_000,
    retry: false,
  });
  const data: Impact | undefined = impact.data;
  const live = useRealtimeQuery(
    projectId,
    'evaluation',
    [...evaluationKeys.all(projectId), 'latest', data?.impact_token],
    '',
    !!data?.impact_token,
  );
  const assessment = useQuery({
    queryKey: [...evaluationKeys.all(projectId), 'latest', data?.impact_token],
    queryFn: () => evaluationsApi.latest(projectId, data!.impact_token),
    enabled: !!data?.impact_token,
    refetchInterval: (q) => {
      const running = Boolean(q.state.data && ['queued', 'running'].includes(q.state.data.status));
      return liveInterval(live, running, running ? 2000 : false);
    },
  });
  const evaluated = assessment.data?.id ? assessment.data : null;
  const summary = evaluated?.summary;
  const unsettled = !!evaluated && ['queued', 'running'].includes(evaluated.status);
  const needsReview = !!summary && (summary.regressed > 0 || (summary.changed ?? 0) > 0);
  const unverified =
    !!evaluated &&
    (evaluated.status !== 'completed' ||
      (summary
        ? (summary.needs_acknowledgement ?? summary.unverified + summary.failed) > 0
        : true));
  const identity = JSON.stringify([
    changes,
    applies,
    candidate,
    data,
    evaluated?.id,
    evaluated?.revision,
  ]);
  const meant = consent === identity;
  const baseline = data ? (data.confirmed_read ?? data.questions_read) > 0 : false;
  const conflicts = data?.conflicts ?? [];
  const allowed = data
    ? !impact.isFetching &&
      !assessment.isPending &&
      !assessment.isError &&
      !unsettled &&
      !needsReview &&
      conflicts.length === 0 &&
      ((data.safe && baseline && !unverified) || meant)
    : false;
  useEffect(() => onAllowed?.(allowed), [allowed, onAllowed]);
  useEffect(() => {
    if (data)
      onRead?.({
        ...data,
        evaluation_id: evaluated?.id ?? null,
        evaluation_revision: evaluated?.revision ?? null,
        acknowledge_unverified: meant,
      });
  }, [data, evaluated?.id, evaluated?.revision, meant, onRead]);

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
        <p>{tr('impactFailed')}</p>
        {impact.error.message}
        <button type="button" onClick={() => void impact.refetch()}>
          {tr('retryImpact')}
        </button>
      </div>
    );
  }
  const { counts } = data!;
  const differing = data!.differing.slice(0, shown);
  // Run and not counted in time (or failed): reading again may count it. Those past the
  // six compared are not run again by asking the same reading.
  const retriable = data!.differing.some(
    (r) => r.how === 'changes' && r.compared != null && r.compared.same == null,
  );
  const compared =
    data!.results_compared ?? data!.differing.filter((r) => r.compared?.same != null).length;
  const hasHistory =
    data!.questions_read > 0 || baseline || compared > 0 || data!.differing.length > 0;
  const emptyHistory =
    !hasHistory &&
    !focus &&
    !evaluated &&
    !(data!.results_unchecked ?? 0) &&
    !assessment.isError &&
    !conflicts.length;
  return (
    <div className="impact" data-safe={data!.safe} data-empty-history={emptyHistory || undefined}>
      <p className="impact-head">
        <Radar size={14} aria-hidden="true" />
        {t('impact.title', { version: data!.base_version + 1 })}
      </p>
      {hasHistory && <p className="field-hint">{tr('recompile')}</p>}
      {data!.focus && <FocusAnswer reading={data!.focus} />}
      {data!.reached_total > 0 && (
        <ul className="impact-reach" aria-label={t('impact.reach')}>
          {data!.reached.slice(0, SHOWN_REACH).map((r) => (
            <li
              key={`${r.kind}:${r.id}`}
              data-how={r.how}
              title={r.through && t('impact.through', { through: r.through })}
            >
              <em>{t(`impact.how.${r.how}`)}</em>
              {t(`impact.kind.${r.kind}`)} {r.labels?.[locale()] || r.label}
            </li>
          ))}
          {data!.reached_total > SHOWN_REACH && (
            <li className="impact-more">
              {t('impact.more', { count: data!.reached_total - SHOWN_REACH })}
            </li>
          )}
        </ul>
      )}
      {hasHistory && (
        <>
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
              compared,
            })}
          </p>
        </>
      )}
      {data!.results && Object.values(data!.results).some(Boolean) && (
        <p className="impact-results" aria-label={t('impact.resultsTitle')}>
          <strong>{t('impact.resultsTitle')}</strong>
          {RESULT_GROUPS.map((group) => (
            <span key={group} data-group={group}>
              {t(`impact.results.${group}`, { count: data!.results![group] })}
            </span>
          ))}
        </p>
      )}
      {!baseline && (
        <p className={emptyHistory ? 'impact-questions' : 'impact-error'}>{tr('noBaseline')}</p>
      )}
      {(data!.results_unchecked ?? 0) > 0 && (
        <p className="field-hint">{tr('unchecked', { count: data!.results_unchecked })}</p>
      )}
      {differing.length > 0 && (
        <ul className="impact-differing">
          {differing.map((r) => (
            <li key={r.question_id} data-how={r.how}>
              <span>
                {r.confirmed ? (
                  <b className="impact-confirmed">{t('impact.confirmed')}</b>
                ) : (
                  r.referenced && <b className="impact-confirmed">{t('impact.referenced')}</b>
                )}
                <em>{t(`impact.question.${r.how}`)}</em> {r.question}
              </span>
              {r.how === 'breaks' ? (
                <small className="impact-error">{r.error && jobError(r.error)}</small>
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
      {retriable && !impact.isFetching && (
        <button type="button" className="impact-run" onClick={() => void impact.refetch()}>
          {t('impact.compareAgain')}
        </button>
      )}
      {(evaluated || assessment.isError) && (
        <section className="impact-evaluation" aria-label={tr('evaluationReview')}>
          <strong>{tr('evaluationReview')}</strong>
          {assessment.isError && <p role="alert">{tr('evaluationLoadFailed')}</p>}
          {needsReview && <p className="form-error">{tr('evaluationChanged')}</p>}
          {(unsettled || unverified) && <p>{tr('evaluationPending')}</p>}
          {evaluated && (
            <>
              <button type="button" onClick={() => setReviewingEvaluation(true)}>
                {tr('evaluationOpen')}
              </button>
              <EvaluationDialog
                projectId={projectId}
                canEdit={!!onAllowed}
                initialRunId={evaluated.id}
                open={reviewingEvaluation}
                onClose={() => setReviewingEvaluation(false)}
              />
            </>
          )}
        </section>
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
      ) : data!.safe && baseline && !unverified && !needsReview && !unsettled ? (
        <p className="impact-verdict">
          <CheckCircle2 size={14} aria-hidden="true" />
          {tr('measured')}
        </p>
      ) : onAllowed && !needsReview && !unsettled ? (
        <label className="impact-verdict" data-warn>
          <input
            type="checkbox"
            checked={meant}
            onChange={(e) => setConsent(e.target.checked ? identity : null)}
          />
          {!emptyHistory && <AlertTriangle size={14} aria-hidden="true" />}
          {tr(emptyHistory ? 'acknowledgeNoHistory' : 'acknowledge')}
        </label>
      ) : null}
      {!emptyHistory && <p className="field-hint">{tr('noProof')}</p>}
    </div>
  );
}
