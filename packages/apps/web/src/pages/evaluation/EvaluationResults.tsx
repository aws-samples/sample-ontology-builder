import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { LoadError } from '../../components/LoadError';
import { formatBytes } from '../../lib/analyses';
import { evaluationsApi, evaluationKeys, type EvaluationAnswer } from '../../lib/evaluations';
import type { QuestionModel } from '../../lib/questions';

export function EvaluationResults({
  projectId,
  runId,
  models = [],
}: {
  projectId: string;
  runId: string;
  models?: QuestionModel[];
}) {
  const { t } = useTranslation('evaluation');
  const query = useQuery({
    queryKey: evaluationKeys.run(projectId, runId),
    queryFn: () => evaluationsApi.run(projectId, runId),
    refetchInterval: (q) =>
      !q.state.data || ['queued', 'running'].includes(q.state.data.status) ? 2000 : false,
  });
  if (query.isError) return <LoadError error={query.error} onRetry={() => void query.refetch()} />;
  const run = query.data;
  if (!run) return <p role="status">{t('starting')}</p>;
  const results = run.results ?? [];
  const gained = results.filter((r) => r.change === 'improved');
  const lost = results.filter((r) => r.change === 'regressed');
  const modelName = (id?: string) =>
    models.find((m) => m.id === id)?.label || id || t('defaultModel');
  return (
    <section className="evaluation-results" aria-label={t('result')}>
      <header>
        <strong>{t(`status.${run.status}`)}</strong>
        <span>{t('scope', { version: run.base_version, count: run.cases.length })}</span>
        <span>{t('progress', { done: results.length, count: run.cases.length })}</span>
      </header>
      <p className="field-hint">
        {t('live')} · {run.today}
      </p>
      {run.error && (
        <p className="form-error" role="alert">
          {run.error}
        </p>
      )}
      {run.compare && results.length > 0 && (
        <section className="learning-outcome" aria-label={t('learning')}>
          <h3>{t('learning')}</h3>
          <div>
            <section data-kind="gained">
              <strong>{gained.length}</strong>
              <span>{t('gained')}</span>
              {gained.length ? (
                <ul>
                  {gained.map((r) => (
                    <li key={r.case_id}>
                      {run.cases.find((c) => c.id === r.case_id)?.question ?? r.title}
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="field-hint">{t('noGain')}</p>
              )}
            </section>
            <section data-kind="lost">
              <strong>{lost.length}</strong>
              <span>{t('lost')}</span>
              <ul>
                {lost.map((r) => (
                  <li key={r.case_id}>
                    {run.cases.find((c) => c.id === r.case_id)?.question ?? r.title}
                  </li>
                ))}
              </ul>
            </section>
          </div>
        </section>
      )}
      {results.map((r) => (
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
            <AnswerResult
              answer={r.before}
              label={`${run.compare ? t('before') : t('result')} · ${modelName(run.model_id)}`}
            />
            {r.after && (
              <AnswerResult
                answer={r.after}
                label={`${t('after')} · ${modelName(run.candidate_model_id)}`}
              />
            )}
          </div>
        </article>
      ))}
    </section>
  );
}

function AnswerResult({ answer, label }: { answer: EvaluationAnswer; label: string }) {
  const { t } = useTranslation('evaluation');
  const status = (value: string) =>
    (['answered', 'needs_clarification', 'not_answerable', 'split', 'cancelled'] as const).find(
      (s) => s === value,
    );
  const actualStatus = status(answer.status);
  const scalar = answer.rows?.length === 1 && answer.columns?.length === 1;
  return (
    <section className="evaluation-answer">
      <h5>
        {label} ·{' '}
        <span data-verdict={answer.verdict}>{t(`verdict.${answer.verdict ?? 'unverified'}`)}</span>
      </h5>
      <p className="field-hint">
        {actualStatus ? t(`answerStatus.${actualStatus}`) : t('verdict.unverified')} ·{' '}
        {t('elapsed', { ms: answer.elapsed_ms ?? 0 })} ·{' '}
        {t('scanned', { bytes: formatBytes(answer.billed_bytes ?? 0) })}
      </p>
      {answer.error && <p className="form-error">{answer.error}</p>}
      {answer.message && <p>{answer.message}</p>}
      {scalar && (
        <div className="evaluation-scalar">
          <strong>{answer.rows?.[0]?.[0] ?? '—'}</strong>
          <span>{answer.columns?.[0]}</span>
        </div>
      )}
      <ul className="evaluation-check-results">
        {(answer.checks ?? []).map((c, i) => (
          <li key={i} data-verdict={c.verdict}>
            <strong>
              {t(`types.${c.kind}`)} · {t(`verdict.${c.verdict}`)}
            </strong>
            {c.score != null && <span>{c.score.toFixed(2)}</span>}
            {c.reason && c.kind !== 'status' && <small>{c.reason}</small>}
          </li>
        ))}
      </ul>
      {answer.sql && (
        <details>
          <summary>SQL</summary>
          <pre>{answer.sql}</pre>
        </details>
      )}
      {!!answer.columns?.length && !scalar && (
        <details open={answer.verdict === 'failed'}>
          <summary>{t('preview', { count: answer.total_rows ?? 0 })}</summary>
          <div className="evaluation-table">
            <table>
              <thead>
                <tr>
                  {answer.columns.map((c, i) => (
                    <th key={i}>{c}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {(answer.rows ?? []).map((r, i) => (
                  <tr key={i}>
                    {r.map((v, j) => (
                      <td key={j}>{v ?? 'NULL'}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      )}
    </section>
  );
}
