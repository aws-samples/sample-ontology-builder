import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { LoadError } from '../../components/LoadError';
import { locale } from '../../i18n';
import { formatBytes } from '../../lib/analyses';
import { evaluationsApi, evaluationKeys, type EvaluationOutcome } from '../../lib/evaluations';
import { jobError } from '../../lib/jobs';
import type { QuestionModel } from '../../lib/questions';
import { EvaluationAnswerView } from './EvaluationAnswerView';
import { useRealtimeQuery } from '../../lib/useRealtime';
import { liveInterval } from '../../lib/realtime';
import { EvaluationImprovements } from './EvaluationImprovements';
import { EvaluationLoading } from './EvaluationLoading';
import { EvaluationPager } from './EvaluationPager';

export function EvaluationResults({
  projectId,
  runId,
  models = [],
  canEdit = false,
  onReference,
  onRun,
}: {
  projectId: string;
  runId: string;
  models?: QuestionModel[];
  canEdit?: boolean;
  onReference?: (id: string) => void;
  onRun?: (id: string) => void;
}) {
  const { t } = useTranslation('evaluation');
  const cache = useQueryClient();
  const [offset, setOffset] = useState(0);
  const [filter, setFilter] = useState<EvaluationOutcome>();
  const [reviewing, setReviewing] = useState<string | null>(null);
  const [reason, setReason] = useState('');
  const [improvements, setImprovements] = useState(false);
  const live = useRealtimeQuery(
    projectId,
    'evaluation',
    [...evaluationKeys.run(projectId, runId), offset, filter],
    runId,
  );
  const query = useQuery({
    queryKey: [...evaluationKeys.run(projectId, runId), offset, filter],
    queryFn: () => evaluationsApi.run(projectId, runId, offset, filter),
    // Another page or filter of this run keeps its header while the results load; the
    // component is keyed by run, so another run never shows this one's data.
    placeholderData: keepPreviousData,
    refetchInterval: (q) => {
      const running = q.state.data
        ? ['queued', 'running'].includes(q.state.data.status)
        : q.state.status === 'pending';
      return liveInterval(live, running, running ? 2000 : false);
    },
  });
  const refresh = () => void cache.invalidateQueries({ queryKey: evaluationKeys.all(projectId) });
  const action = useMutation({
    mutationFn: (kind: 'cancel' | 'resume') => evaluationsApi[kind](projectId, runId),
    onSuccess: refresh,
  });
  const intend = useMutation({
    mutationFn: () =>
      evaluationsApi.intended(projectId, runId, reviewing!, query.data!.revision, reason),
    onSuccess: () => {
      setReviewing(null);
      setReason('');
      refresh();
    },
  });
  if (query.isError) return <LoadError error={query.error} onRetry={() => void query.refetch()} />;
  const run = query.data;
  if (!run) return <EvaluationLoading label={t('result')} />;
  // The previous page's results stand in only for the header; never as this page's.
  const turning = query.isPlaceholderData;
  const results = run.results ?? [];
  const sum = run.summary;
  const count = sum?.cases ?? run.cases.length;
  const modelName = (id?: string) =>
    models.find((m) => m.id === id)?.label || id || t('defaultModel');
  const ms = (value?: number | null) =>
    value == null ? '—' : t('elapsed', { ms: value.toLocaleString(locale()) });
  const stats = [
    ['improved', sum?.improved ?? results.filter((r) => r.change === 'improved').length],
    ['regressed', sum?.regressed ?? results.filter((r) => r.change === 'regressed').length],
    ['changed', sum?.changed ?? 0],
    ['intended', sum?.intended ?? 0],
    ['unverified', sum?.unverified ?? 0],
  ] as const;
  if (improvements)
    return (
      <section>
        <Button variant="secondary" onClick={() => setImprovements(false)}>
          {t('improvements.back')}
        </Button>
        <EvaluationImprovements
          projectId={projectId}
          runId={runId}
          canEdit={canEdit}
          onReference={onReference}
          onRun={onRun}
        />
      </section>
    );
  return (
    <section className="evaluation-results" aria-label={t('result')}>
      <header>
        <strong>{t(`status.${run.status}`)}</strong>
        <span>{t('scope', { version: run.base_version, count })}</span>
        <span>{t('progress', { done: sum?.completed ?? results.length, count })}</span>
        {canEdit && ['queued', 'running'].includes(run.status) && (
          <Button
            variant="secondary"
            disabled={run.cancel_requested || action.isPending}
            onClick={() => action.mutate('cancel')}
          >
            {t(run.cancel_requested ? 'stopping' : 'stopRun')}
          </Button>
        )}
        {canEdit && run.status === 'interrupted' && (
          <Button disabled={action.isPending} onClick={() => action.mutate('resume')}>
            {t('resumeRun')}
          </Button>
        )}
      </header>
      {!['queued', 'running'].includes(run.status) && (
        <Button variant="secondary" onClick={() => setImprovements(true)}>
          {t('improvements.title')}
        </Button>
      )}
      <p className="field-hint">
        {t('live')} · {run.today}
      </p>
      {run.runtime?.improvement_data_unfixed && (
        <p className="field-hint">{t('improvements.liveNotice')}</p>
      )}
      {(run.error || action.error || intend.error) && (
        <p className="form-error" role="alert">
          {action.error?.message ?? intend.error?.message ?? jobError(run.error)}
        </p>
      )}
      <section className="evaluation-performance" aria-label={t('performance')}>
        <div>
          <span>{t('latencyMedian')}</span>
          <strong>{ms(sum?.latency_p50_ms)}</strong>
          {run.compare && (
            <small>
              {t('before')} {ms(sum?.before_latency_p50_ms)} → {ms(sum?.latency_p50_ms)}
            </small>
          )}
        </div>
        <div>
          <span>{t('latencyTail')}</span>
          <strong>{ms(sum?.latency_p95_ms)}</strong>
        </div>
        <div>
          <span>{t('scanUsage')}</span>
          <strong>{formatBytes(sum?.billed_bytes ?? 0)}</strong>
          <small>{t('budgetOf', { bytes: formatBytes(sum?.max_scan_bytes ?? 0) })}</small>
        </div>
      </section>
      <p className="field-hint">{t('latencyScope')}</p>
      {!!sum?.unknown_bytes && (
        <p className="field-hint">{t('unknownScan', { bytes: formatBytes(sum.unknown_bytes) })}</p>
      )}
      {run.compare && (
        <section className="learning-outcome" aria-label={t('learning')}>
          <h3>{t('learning')}</h3>
          <div className="evaluation-outcome-filters" role="group" aria-label={t('outcomeFilter')}>
            <button
              type="button"
              aria-pressed={!filter}
              onClick={() => {
                setFilter(undefined);
                setOffset(0);
              }}
            >
              {t('allResults')}
            </button>
            {stats.map(([kind, amount]) => (
              <button
                key={kind}
                type="button"
                data-verdict={kind}
                aria-pressed={filter === kind}
                onClick={() => {
                  setFilter(kind);
                  setOffset(0);
                }}
              >
                <strong>{amount}</strong>
                <span>{t(`change.${kind}`)}</span>
              </button>
            ))}
          </div>
        </section>
      )}
      {turning && <EvaluationLoading label={t('resultPages')} />}
      {!turning && !results.length && run.status === 'completed' && <p>{t('noMatch')}</p>}
      {(turning ? [] : results).map((r) => (
        <article key={r.case_id} className="evaluation-case-result">
          <h4>
            {r.title}{' '}
            <small data-verdict={r.change}>
              {run.compare ? t(`change.${r.change ?? 'unverified'}`) : ''}
            </small>
          </h4>
          {run.cases.find((c) => c.id === r.case_id)?.question !== r.title && (
            <p className="evaluation-result-question">
              {run.cases.find((c) => c.id === r.case_id)?.question}
            </p>
          )}
          <div className={r.after ? 'evaluation-comparison' : ''}>
            <EvaluationAnswerView
              answer={r.before}
              label={`${run.compare ? t('before') : t('result')} · ${modelName(run.model_id)}`}
            />
            {r.after && (
              <EvaluationAnswerView
                answer={r.after}
                label={`${t('after')} · ${modelName(run.candidate_model_id)}`}
              />
            )}
          </div>
          {r.after && (
            <p className="evaluation-latency-delta">
              {t('latencyDifference', {
                ms: ((r.after.elapsed_ms ?? 0) - (r.before.elapsed_ms ?? 0)).toLocaleString(
                  locale(),
                ),
              })}
            </p>
          )}
          {r.intended_reason && (
            <p className="evaluation-intended-note">
              {t('intendedReason')} · {r.intended_reason} · {r.reviewed_by}
            </p>
          )}
          {canEdit &&
            run.status === 'completed' &&
            ['regressed', 'changed'].includes(r.change ?? '') &&
            (reviewing === r.case_id ? (
              <form
                className="evaluation-intent-form"
                onSubmit={(e) => {
                  e.preventDefault();
                  intend.mutate();
                }}
              >
                <label className="reference-field">
                  {t('intendedReason')}
                  <textarea
                    rows={2}
                    minLength={5}
                    maxLength={2000}
                    required
                    value={reason}
                    onChange={(e) => setReason(e.target.value)}
                  />
                </label>
                <p className="field-hint">{t('intendedHint')}</p>
                <div className="evaluation-actions">
                  <Button variant="secondary" onClick={() => setReviewing(null)}>
                    {t('cancel')}
                  </Button>
                  <Button type="submit" disabled={intend.isPending || reason.trim().length < 5}>
                    {t('confirmIntended')}
                  </Button>
                </div>
              </form>
            ) : (
              <Button
                variant="secondary"
                onClick={() => {
                  setReviewing(r.case_id);
                  setReason('');
                }}
              >
                {t('reviewChange')}
              </Button>
            ))}
        </article>
      ))}
      {(offset > 0 || run.next != null) && (
        <EvaluationPager
          label={t('resultPages')}
          position={`${offset + 1}–${offset + results.length} / ${run.matched ?? sum?.completed ?? results.length}`}
          hasPrevious={!turning && offset > 0}
          hasNext={!turning && run.next != null}
          onPrevious={() => setOffset((n) => Math.max(0, n - 20))}
          onNext={() => run.next != null && setOffset(run.next)}
        />
      )}
    </section>
  );
}
