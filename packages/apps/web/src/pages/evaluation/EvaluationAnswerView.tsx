import { useTranslation } from 'react-i18next';
import { locale } from '../../i18n';
import { formatBytes } from '../../lib/analyses';
import type { EvaluationAnswer } from '../../lib/evaluations';
import { jobError } from '../../lib/jobs';

export function EvaluationAnswerView({
  answer,
  label,
}: {
  answer: EvaluationAnswer;
  label: string;
}) {
  const { t } = useTranslation('evaluation');
  const status = (
    ['answered', 'needs_clarification', 'not_answerable', 'split', 'cancelled'] as const
  ).find((s) => s === answer.status);
  const scalar = answer.rows?.length === 1 && answer.columns?.length === 1;
  const requirements = Array.isArray(answer.coverage?.requirements)
    ? answer.coverage.requirements.filter(
        (item): item is { requested: string; status: string; reason?: string } =>
          !!item &&
          typeof item === 'object' &&
          typeof item.requested === 'string' &&
          typeof item.status === 'string',
      )
    : [];
  return (
    <section className="evaluation-answer">
      <h5>
        {label} ·{' '}
        <span data-verdict={answer.verdict}>{t(`verdict.${answer.verdict ?? 'unverified'}`)}</span>
        {answer.passed_by === 'clarification' && <> · {t('passedByClarification')}</>}
      </h5>
      <p className="field-hint">
        {status ? t(`answerStatus.${status}`) : t('verdict.unverified')} ·{' '}
        {t('elapsed', { ms: (answer.elapsed_ms ?? 0).toLocaleString(locale()) })} ·{' '}
        {t('scanned', { bytes: formatBytes(answer.billed_bytes ?? 0) })}
      </p>
      {answer.evidence_mode === 'unavailable' && (
        <p className="field-hint">{t('candidateEvidence')}</p>
      )}
      {answer.error && <p className="form-error">{jobError(answer.error)}</p>}
      {answer.message && <p>{jobError(answer.message)}</p>}
      {scalar && (
        <div className="evaluation-scalar">
          <strong>{answer.rows?.[0]?.[0] ?? '—'}</strong>
          <span>{answer.columns?.[0]}</span>
        </div>
      )}
      {answer.clarification && (
        <ul className="evaluation-check-results">
          <li data-verdict={answer.clarification.verdict}>
            <strong>
              {t('clarificationGrade')} · {t(`verdict.${answer.clarification.verdict}`)}
            </strong>
            {answer.clarification.reason && <small>{jobError(answer.clarification.reason)}</small>}
          </li>
        </ul>
      )}
      <ul className="evaluation-check-results">
        {(answer.checks ?? []).map((c, i) => (
          <li key={i} data-verdict={c.verdict}>
            <strong>
              {t(`types.${c.kind}`)} · {t(`verdict.${c.verdict}`)}
            </strong>
            {c.score != null && <span>{c.score.toFixed(2)}</span>}
            {c.reason && c.kind !== 'status' && <small>{jobError(c.reason)}</small>}
          </li>
        ))}
      </ul>
      {!!answer.coverage?.state && (
        <details open={answer.coverage.state !== 'complete'}>
          <summary>{t('requirementCoverage')}</summary>
          <ul className="evaluation-check-results">
            {requirements.map((item, index) => {
              const state =
                item.status === 'complete'
                  ? 'passed'
                  : item.status === 'missing'
                    ? 'failed'
                    : 'unverified';
              return (
                <li key={index} data-verdict={state}>
                  <strong>
                    {item.requested} · {t(`verdict.${state}`)}
                  </strong>
                  {typeof item.reason === 'string' && <small>{item.reason}</small>}
                </li>
              );
            })}
          </ul>
          {!requirements.length && <p className="field-hint">{t('requirementUnverified')}</p>}
        </details>
      )}
      {answer.sql && (
        <details>
          <summary>SQL</summary>
          <pre>{answer.sql}</pre>
        </details>
      )}
      {!!answer.columns?.length && !scalar && (
        <details open={answer.verdict === 'failed'}>
          <summary>
            {answer.truncated
              ? t('previewCut', { count: answer.row_lower_bound ?? answer.rows?.length ?? 0 })
              : t('preview', { count: answer.total_rows ?? answer.rows?.length ?? 0 })}
          </summary>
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
