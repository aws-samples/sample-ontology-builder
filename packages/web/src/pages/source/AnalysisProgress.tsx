import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, RefreshCw, X } from 'lucide-react';
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import i18n, { locale } from '../../i18n';
import { refetchWhile } from '../../lib/activity';
import { analysesApi, formatBytes, type AnalysisRun, type TableStatus } from '../../lib/analyses';
import { sourcesApi, type Source } from '../../lib/sources';
import { jobError } from '../../lib/jobs';
import { keys } from '../../lib/query-keys';

const dateTime = (value: Date) =>
  new Intl.DateTimeFormat(locale(), { dateStyle: 'medium', timeStyle: 'short' }).format(value);

type Stage = 'import' | 'profile' | 'link' | 'interpret' | 'publish';
type StageState = 'done' | 'active' | 'waiting' | 'failed';

const RUN_STAGES: Stage[] = ['profile', 'link', 'interpret', 'publish'];
// How much of the whole each stage is, for one progress bar across them.
const WEIGHT: Record<Stage, number> = {
  import: 1,
  profile: 3.5,
  link: 1.5,
  interpret: 3,
  publish: 1,
};

type CsvFile = Extract<Source, { kind: 'csv_upload' }>['config']['tables'][number];

function runStageState(run: AnalysisRun | undefined, stage: Stage): StageState {
  if (!run) return 'waiting';
  if (run.status === 'succeeded') return 'done';
  const current = RUN_STAGES.indexOf(run.stage as Stage);
  const at = current === -1 ? 0 : current;
  const index = RUN_STAGES.indexOf(stage);
  if (index < at) return 'done';
  if (index === at) return run.status === 'failed' ? 'failed' : 'active';
  return 'waiting';
}

/** How far a stage is, 0 to 1. */
function stageFraction(stage: Stage, state: StageState, run?: AnalysisRun, files?: CsvFile[]) {
  if (state === 'done') return 1;
  if (state !== 'active') return 0;
  if (stage === 'import' && files?.length) {
    return files.filter((f) => f.status !== 'importing').length / files.length;
  }
  if (run && run.table_count) {
    if (stage === 'profile') return run.profiled_done / run.table_count;
    if (stage === 'interpret') return run.interpreted_done / run.table_count;
  }
  return 0.5;
}

function stageResult(stage: Stage, run?: AnalysisRun, files?: CsvFile[]): string {
  if (stage === 'import') {
    if (!files?.length) return '';
    const ready = files.filter((f) => f.status === 'ready').length;
    const failed = files.filter((f) => f.status === 'failed').length;
    return (
      i18n.t('sources:analysis.result.imported', { ready, total: files.length }) +
      (failed ? ` · ${i18n.t('sources:analysis.result.importFailed', { count: failed })}` : '')
    );
  }
  if (!run) return '';
  if (stage === 'profile') {
    return i18n.t('sources:analysis.result.profiled', {
      done: run.tables.length || run.profiled_done,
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

/** A clock that moves while `running`. */
function useNow(running: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [running]);
  return now;
}

function elapsed(from: string, to: number): string {
  const seconds = Math.max(0, Math.round((to - new Date(from).getTime()) / 1000));
  const m = Math.floor(seconds / 60);
  return `${m}:${String(seconds % 60).padStart(2, '0')}`;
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
    queryKey: keys.analyses(projectId, sourceId),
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
    queryKey: keys.analyses(projectId, sourceId),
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
  source,
}: {
  projectId: string;
  sourceId: string;
  canEdit: boolean;
  /** A CSV source's files are imported first: that is the pipeline's first stage. */
  source?: Source;
}) {
  const { t } = useTranslation(['sources', 'common']);
  const queryClient = useQueryClient();
  const latest = useLatestAnalysis(projectId, sourceId);
  const start = useMutation({
    mutationFn: () => analysesApi.start(projectId, sourceId),
    onSettled: () =>
      queryClient.invalidateQueries({ queryKey: keys.analyses(projectId, sourceId) }),
  });
  const files = source?.kind === 'csv_upload' ? source.config.tables : undefined;
  const importing = source?.status === 'importing';
  // While files are imported, the analysis to come has not started: the last one is not it.
  const run = importing ? undefined : latest.data;
  const unverified = Object.values(run?.unverified ?? {}).reduce((a, b) => a + b, 0);
  const catalogKey = source?.capture?.catalog_key;
  const catalog = useQuery({
    queryKey: keys.catalog(projectId, sourceId, catalogKey),
    queryFn: () => sourcesApi.catalog(projectId, sourceId),
    enabled: Boolean(catalogKey) && !importing,
  });
  const running = importing || run?.status === 'running';
  const now = useNow(running);

  const stages: Stage[] = files ? ['import', ...RUN_STAGES] : RUN_STAGES;
  const states = stages.map((stage): StageState => {
    if (stage === 'import') {
      if (importing) return 'active';
      return files?.some((f) => f.status === 'failed') && !run ? 'failed' : 'done';
    }
    return importing ? 'waiting' : runStageState(run, stage);
  });
  const total = stages.reduce((sum, stage) => sum + WEIGHT[stage], 0);
  const progress =
    stages.reduce(
      (sum, stage, i) => sum + WEIGHT[stage] * stageFraction(stage, states[i], run, files),
      0,
    ) / total;
  const activeIndex = states.findIndex((s) => s === 'active' || s === 'failed');
  const status = importing ? 'running' : run?.status;
  const startedAt = run?.started_at ?? source?.updated_at;
  const problems = run?.tables.filter((table) => table.status !== 'profiled') ?? [];

  // One tile per table: its file while importing, its profile once read.
  const profiled = new Map(run?.tables.map((r) => [`${r.database}.${r.table}`, r.status]));
  const tiles: { key: string; name: string; state: string; title: string }[] = importing
    ? (files ?? []).map((f) => ({
        key: f.table_name,
        name: f.table_name,
        state: f.status === 'importing' ? 'active' : f.status === 'ready' ? 'done' : 'failed',
        title: f.file_name,
      }))
    : (catalog.data?.tables ?? []).map((table) => {
        const id = `${table.database}.${table.name}`;
        const result = profiled.get(id);
        const profiling = run?.status === 'running' && run.stage === 'profile';
        return {
          key: id,
          name: table.name,
          state: result
            ? result === 'profiled'
              ? 'done'
              : result === 'failed'
                ? 'failed'
                : 'partial'
            : profiling
              ? 'active'
              : run?.status === 'running'
                ? 'waiting'
                : 'done',
          title: result ? t(`analysis.tableStatus.${result}`) : '',
        };
      });

  return (
    <section className="analysis-progress" aria-label={t('analysis.label')}>
      <div className="analysis-hero" data-status={status ?? 'none'}>
        <div className="analysis-hero-head">
          <p className="analysis-status" data-status={status}>
            <span className="analysis-dot" aria-hidden="true" />
            <strong>
              {!status
                ? latest.isPending
                  ? t('common:loading')
                  : t('analysis.none')
                : status === 'running'
                  ? activeIndex >= 0
                    ? t('analysis.runningStage', {
                        stage: t(`stage.${stages[activeIndex]}`),
                        step: activeIndex + 1,
                        steps: stages.length,
                      })
                    : t('analysis.running')
                  : status === 'succeeded'
                    ? t('analysis.succeeded')
                    : t('analysis.failed')}
            </strong>
            {startedAt && (
              <span className="analysis-when">
                {running
                  ? t('analysis.elapsed', { time: elapsed(startedAt, now) })
                  : dateTime(new Date(run?.finished_at ?? startedAt))}
              </span>
            )}
          </p>
          {canEdit && (
            <Button
              variant="secondary"
              onClick={() => start.mutate()}
              disabled={start.isPending || running}
            >
              <RefreshCw size={15} aria-hidden="true" />
              {latest.data ? t('analysis.rerun') : t('analysis.start')}
            </Button>
          )}
        </div>
        {status && (
          <div
            className="analysis-bar"
            role="progressbar"
            aria-label={t('analysis.progress')}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={Math.round(progress * 100)}
          >
            <span style={{ width: `${Math.round(progress * 100)}%` }} />
          </div>
        )}
        {run && (
          <dl className="analysis-facts">
            <div>
              <dt>{t('analysis.fact.tables')}</dt>
              <dd>{run.table_count}</dd>
            </div>
            <div>
              <dt>{t('analysis.fact.joins')}</dt>
              <dd>{run.relationships.join ?? 0}</dd>
            </div>
            <div>
              <dt>{t('analysis.fact.metrics')}</dt>
              <dd>{run.metrics}</dd>
            </div>
            {unverified > 0 && (
              <div data-unverified>
                <dt>{t('analysis.fact.unverified')}</dt>
                <dd>{unverified}</dd>
                <small>{t('analysis.unverified')}</small>
              </div>
            )}
            <div data-over={run.scanned_bytes > run.budget_bytes || undefined}>
              <dt>{t('analysis.fact.scanned')}</dt>
              <dd>
                {formatBytes(run.scanned_bytes)}
                <small> / {formatBytes(run.budget_bytes)}</small>
              </dd>
              {run.scanned_bytes > run.budget_bytes && (
                <small className="analysis-over">
                  {t('analysis.overBudget', {
                    bytes: formatBytes(run.scanned_bytes - run.budget_bytes),
                  })}
                </small>
              )}
            </div>
            {run.knowledge_version !== null && (
              <div>
                <dt>{t('analysis.fact.knowledge')}</dt>
                <dd>v{run.knowledge_version}</dd>
              </div>
            )}
          </dl>
        )}
        {running && <p className="analysis-note">{t('analysis.keepsGoing')}</p>}
      </div>
      {start.isError && (
        <p className="form-error" role="alert">
          {start.error.message}
        </p>
      )}
      {status && (
        <ol className="analysis-pipeline">
          {stages.map((stage, index) => {
            const state = states[index];
            const fraction = stageFraction(stage, state, run, files);
            return (
              <li key={stage} data-state={state}>
                <span className="pipeline-mark" aria-hidden="true">
                  {state === 'done' ? (
                    <Check size={15} />
                  ) : state === 'failed' ? (
                    <X size={15} />
                  ) : (
                    index + 1
                  )}
                </span>
                <strong>{t(`stage.${stage}`)}</strong>
                <span className="pipeline-what">{t(`analysis.steps.${stage}`)}</span>
                {state === 'active' && (
                  <span className="pipeline-bar" aria-hidden="true">
                    <span style={{ width: `${Math.round(fraction * 100)}%` }} />
                  </span>
                )}
                <span className="pipeline-result">
                  {state === 'waiting' ? '' : stageResult(stage, run, files)}
                </span>
              </li>
            );
          })}
        </ol>
      )}
      {run?.error && (
        <p className="form-error" role="alert">
          {jobError(run.error)}
        </p>
      )}
      {tiles.length > 0 && (
        <section className="analysis-tiles" aria-label={t('analysis.tables')}>
          <h4>
            {importing ? t('analysis.files') : t('analysis.tables')} <span>{tiles.length}</span>
          </h4>
          <ul>
            {tiles.map((tile) => (
              <li key={tile.key} data-state={tile.state} title={tile.title}>
                <span className="tile-mark" aria-hidden="true">
                  {tile.state === 'done' ? (
                    <Check size={11} />
                  ) : tile.state === 'failed' ? (
                    <X size={11} />
                  ) : null}
                </span>
                <code>{tile.name}</code>
              </li>
            ))}
          </ul>
        </section>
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
