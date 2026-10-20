import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { locale } from '../../i18n';
import type { EvaluationSummary } from '../../lib/evaluations';
import { EvaluationPager } from './EvaluationPager';

const PER_PAGE = 6;
/** Runs newest first, the order the list shows and the default pick follows. */
export const newestFirst = (runs: EvaluationSummary[]) =>
  [...runs].sort((a, b) => b.created_at.localeCompare(a.created_at));

const active = (run: EvaluationSummary) => ['queued', 'running'].includes(run.status);

/** One run's row: when, which knowledge, and how far it got or how it came out. */
function RunRow({ run }: { run: EvaluationSummary }) {
  const { t } = useTranslation('evaluation');
  const done = Math.min(run.completed, run.cases);
  const facts = [
    t('scope', { version: run.base_version, count: run.cases }),
    !active(run) && done < run.cases && t('progress', { done, count: run.cases }),
    run.latency_p50_ms != null &&
      `p50 ${t('elapsed', { ms: run.latency_p50_ms.toLocaleString(locale()) })}`,
  ];
  return (
    <>
      <span className="evaluation-run-head">
        <strong>
          {new Date(run.created_at).toLocaleString(locale(), {
            dateStyle: 'medium',
            timeStyle: 'short',
          })}
        </strong>
        <span className="evaluation-run-status" data-status={run.status}>
          {t(`status.${run.status}`)}
        </span>
      </span>
      <span>{facts.filter(Boolean).join(' · ')}</span>
      {active(run) ? (
        // A running run has not judged the rest yet: its progress, not "unverified".
        <span className="evaluation-run-progress">
          <span aria-hidden="true">
            <span style={{ width: `${run.cases ? (done / run.cases) * 100 : 0}%` }} />
          </span>
          {t('progress', { done, count: run.cases })}
        </span>
      ) : (
        <span className="evaluation-run-verdicts">
          <span data-verdict="passed">
            {t('verdict.passed')} {run.passed}
          </span>
          <span data-verdict="failed">
            {t('verdict.failed')} {run.failed}
          </span>
          {run.unverified > 0 && (
            <span data-verdict="unverified">
              {t('verdict.unverified')} {run.unverified}
            </span>
          )}
          {run.compare && <span>{t('changes', run)}</span>}
        </span>
      )}
    </>
  );
}

/** The project's runs, newest first, a page at a time; the chosen one is pressed. */
export function EvaluationRunList({
  runs,
  current,
  onOpen,
}: {
  runs: EvaluationSummary[];
  current: string | null;
  onOpen: (id: string) => void;
}) {
  const { t } = useTranslation('evaluation');
  const sorted = newestFirst(runs);
  const [page, setPage] = useState(() =>
    Math.max(0, Math.floor(sorted.findIndex((r) => r.id === current) / PER_PAGE)),
  );
  const pages = Math.max(1, Math.ceil(sorted.length / PER_PAGE));
  const at = Math.min(page, pages - 1);
  return (
    <section className="evaluation-run-list" aria-label={t('runList')}>
      <ul>
        {sorted.slice(at * PER_PAGE, (at + 1) * PER_PAGE).map((run) => (
          <li key={run.id}>
            <button type="button" aria-pressed={current === run.id} onClick={() => onOpen(run.id)}>
              <RunRow run={run} />
            </button>
          </li>
        ))}
      </ul>
      {pages > 1 && (
        <EvaluationPager
          label={t('runPages')}
          position={`${at + 1} / ${pages}`}
          hasPrevious={at > 0}
          hasNext={at < pages - 1}
          onPrevious={() => setPage(at - 1)}
          onNext={() => setPage(at + 1)}
        />
      )}
    </section>
  );
}
