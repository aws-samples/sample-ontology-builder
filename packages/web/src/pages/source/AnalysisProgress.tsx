import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, RefreshCw } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import i18n, { locale } from '../../i18n';
import { refetchWhile } from '../../lib/activity';
import { analysesApi, formatBytes, type AnalysisRun, type TableStatus } from '../../lib/analyses';

const dateTime = (value: Date) =>
  new Intl.DateTimeFormat(locale(), { dateStyle: 'medium', timeStyle: 'short' }).format(value);

const STEPS = [
  { stage: 'profile' },
  { stage: 'link' },
  { stage: 'interpret' },
  { stage: 'publish' },
] as const;

function stepState(run: AnalysisRun, index: number): 'done' | 'active' | 'waiting' | 'failed' {
  if (run.status === 'succeeded') return 'done';
  const current = STEPS.findIndex((s) => s.stage === run.stage);
  const at = current === -1 ? 0 : current;
  if (index < at) return 'done';
  if (index === at) return run.status === 'failed' ? 'failed' : 'active';
  return 'waiting';
}

function stepResult(run: AnalysisRun, stage: (typeof STEPS)[number]['stage']): string {
  if (stage === 'profile') {
    const done = run.tables.length || run.profiled_done;
    return i18n.t('sources:analysis.result.profiled', {
      done,
      total: run.table_count,
      bytes: formatBytes(run.scanned_bytes),
    });
  }
  if (stage === 'link') {
    const joins = run.relationships.join ?? 0;
    return joins
      ? i18n.t('sources:analysis.result.links', {
          joins,
          shared: run.relationships.shared_domain ?? 0,
        })
      : '';
  }
  if (stage === 'interpret') {
    return run.interpreted
      ? i18n.t('sources:analysis.result.interpreted', {
          count: run.interpreted,
          metrics: run.metrics,
        })
      : i18n.t('sources:analysis.result.interpreting', {
          done: run.interpreted_done,
          total: run.table_count,
        });
  }
  return run.knowledge_version
    ? i18n.t('sources:analysis.result.published', { version: run.knowledge_version })
    : '';
}

function explain(status: TableStatus, error: string): string {
  const column = /stream '\.?(\w+)'/.exec(error)?.[1];
  if (status === 'partial') {
    return column
      ? i18n.t('sources:analysis.explain.partialColumn', { column })
      : i18n.t('sources:analysis.explain.partial');
  }
  if (status === 'skipped_budget') return i18n.t('sources:analysis.explain.skipped');
  return i18n.t('sources:analysis.explain.failed');
}

export function useLatestAnalysis(projectId: string, sourceId: string) {
  return useQuery({
    queryKey: ['analyses', projectId, sourceId],
    queryFn: () => analysesApi.list(projectId, sourceId),
    select: (data) => data.analyses[0],
    refetchInterval: (query) => refetchWhile(query.state.data?.analyses[0]?.status === 'running'),
  });
}

/**
 * The analysis run that made a proposal: the one it names, or, for a proposal recorded
 * before runs were named, the source's latest analysis that published knowledge (each
 * re-analysis replaces the proposals, so theirs are that run's).
 */
export function useProposingAnalysis(projectId: string, sourceId: string, runId: string | null) {
  return useQuery({
    queryKey: ['analyses', projectId, sourceId],
    queryFn: () => analysesApi.list(projectId, sourceId),
    select: (data) =>
      runId
        ? data.analyses.find((run) => run.id === runId)
        : data.analyses.find((run) => run.status === 'succeeded' && run.knowledge_version !== null),
  });
}

export function AnalysisProgress({
  projectId,
  sourceId,
  canEdit,
}: {
  projectId: string;
  sourceId: string;
  canEdit: boolean;
}) {
  const { t } = useTranslation(['sources', 'common']);
  const queryClient = useQueryClient();
  const latest = useLatestAnalysis(projectId, sourceId);
  const start = useMutation({
    mutationFn: () => analysesApi.start(projectId, sourceId),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ['analyses', projectId, sourceId] }),
  });
  const run = latest.data;
  const problems = run?.tables.filter((table) => table.status !== 'profiled') ?? [];
  return (
    <section className="analysis-progress" aria-label={t('analysis.label')}>
      <header>
        <p className="analysis-status" data-status={run?.status}>
          <span className="analysis-dot" aria-hidden="true" />
          {!run
            ? latest.isPending
              ? t('common:loading')
              : t('analysis.none')
            : run.status === 'running'
              ? t('analysis.running')
              : run.status === 'succeeded'
                ? t('analysis.succeeded')
                : t('analysis.failed')}
          {run && (
            <span className="analysis-when">
              {dateTime(new Date(run.finished_at ?? run.started_at))}
            </span>
          )}
        </p>
        {canEdit && (
          <Button
            variant="secondary"
            onClick={() => start.mutate()}
            disabled={start.isPending || run?.status === 'running'}
          >
            <RefreshCw size={15} aria-hidden="true" />
            {run ? t('analysis.rerun') : t('analysis.start')}
          </Button>
        )}
      </header>
      {start.isError && (
        <p className="form-error" role="alert">
          {start.error.message}
        </p>
      )}
      {run && (
        <ol className="analysis-steps">
          {STEPS.map((step, index) => {
            const state = stepState(run, index);
            return (
              <li key={step.stage} data-state={state}>
                <span className="step-mark" aria-hidden="true">
                  {state === 'done' ? <Check size={14} /> : index + 1}
                </span>
                <strong>{t(`stage.${step.stage}`)}</strong>
                <span className="step-what">{t(`analysis.steps.${step.stage}`)}</span>
                <span className="step-result">
                  {state === 'waiting' ? '' : stepResult(run, step.stage)}
                </span>
              </li>
            );
          })}
        </ol>
      )}
      {run?.error && (
        <p className="form-error" role="alert">
          {run.error}
        </p>
      )}
      {problems.length > 0 && (
        <div className="analysis-problems">
          <h4>{t('analysis.problems')}</h4>
          <ul>
            {problems.map((table) => (
              <li key={`${table.database}.${table.table}`} data-status={table.status}>
                <code>{table.table}</code> {t(`analysis.tableStatus.${table.status}`)}
                <span>{explain(table.status, table.error)}</span>
                {table.error && (
                  <details>
                    <summary>{t('analysis.rawError')}</summary>
                    <small>{table.error}</small>
                  </details>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}
