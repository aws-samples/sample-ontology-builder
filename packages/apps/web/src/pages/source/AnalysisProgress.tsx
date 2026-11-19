import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertTriangle, Check, ChevronDown, RefreshCw, X } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { sinceText, useNow } from '../../components/useNow';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import i18n, { locale } from '../../i18n';
import { refetchWhile } from '../../lib/activity';
import {
  analysesApi,
  formatBytes,
  type AnalysisProgressRead,
  type AnalysisRun,
  type TableStatus,
} from '../../lib/analyses';
import { stageProgress, type RunStage } from '../../lib/analysis-steps';
import { estimatedUsd, formatBudget, formatUsd } from '../../lib/budget';
import { sourcesApi, importFiles, type AnalysisBudget, type Source } from '../../lib/sources';
import { jobError } from '../../lib/jobs';
import { keys } from '../../lib/query-keys';
import { combineLive, liveInterval } from '../../lib/realtime';
import { useRealtimeQuery } from '../../lib/useRealtime';
import { AnalysisFlow } from './AnalysisFlow';
import type { SourceContextStep } from './SourceContextPanel';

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

/** How far a stage is, 0 to 1, from what was recorded; null where nothing counts it. */
function stageFraction(
  stage: Stage,
  state: StageState,
  run?: AnalysisRun,
  files?: CsvFile[],
  progress?: AnalysisProgressRead,
): number | null {
  if (state === 'done') return 1;
  if (state !== 'active') return 0;
  if (stage === 'import') {
    return files?.length
      ? files.filter((f) => f.status !== 'importing').length / files.length
      : null;
  }
  return run ? stageProgress(stage, run, progress).fraction : null;
}

/** What an active stage has done so far, where its worker recorded it. */
function activeResult(stage: RunStage, run: AnalysisRun, progress?: AnalysisProgressRead) {
  const at = stageProgress(stage, run, progress);
  if (stage === 'link' && at.queries !== undefined) {
    return i18n.t('sources:analysis.result.queries', { count: at.queries });
  }
  if (stage === 'publish' && at.done !== undefined && at.total !== undefined) {
    const { done, total } = at;
    return at.phase
      ? i18n.t('sources:analysis.result.verifying', {
          phase: i18n.t(`sources:analysis.phase.${at.phase}`),
          done,
          total,
        })
      : i18n.t('sources:analysis.result.verifyingSteps', { done, total });
  }
  return '';
}

function stageResult(
  stage: Stage,
  state: StageState,
  run?: AnalysisRun,
  files?: CsvFile[],
  progress?: AnalysisProgressRead,
): string {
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
  if (state === 'active' && (stage === 'link' || stage === 'publish')) {
    const doing = activeResult(stage, run, progress);
    if (doing) return doing;
  }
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
  if (!run.knowledge_version) return '';
  // A candidate waits for review: it is not said to be applied (analysis-flow.ts too).
  const publication =
    progress?.run_id === run.id && progress.status === run.status
      ? progress.publication
      : run.knowledge_status === 'candidate' || run.candidate || run.held_candidate
        ? 'candidate'
        : run.knowledge_status === 'discarded'
          ? 'discarded'
          : undefined;
  const key =
    publication === 'candidate'
      ? 'candidate'
      : publication === 'discarded'
        ? 'discarded'
        : 'published';
  return i18n.t(`sources:analysis.result.${key}`, { version: run.knowledge_version });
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
  // The latest record updates on this source's runs, independently of full history.
  const live = useRealtimeQuery(
    projectId,
    'analysis',
    keys.latestAnalysis(projectId, sourceId),
    '',
    true,
    true,
    sourceId,
  );
  return useQuery({
    queryKey: keys.latestAnalysis(projectId, sourceId),
    queryFn: ({ signal }) => analysesApi.latest(projectId, sourceId, signal),
    enabled: live !== 'connecting',
    select: (data) => data.analyses[0],
    refetchInterval: (query) => {
      const running = query.state.data?.analyses[0]?.status === 'running';
      return liveInterval(live, running, refetchWhile(running));
    },
  });
}

/**
 * The run's phases as recorded (GET …/progress), read on each recorded step while it runs
 * and once more when it ends, for whether its knowledge was applied or waits as a candidate.
 */
export function useAnalysisProgress(projectId: string, sourceId: string, run?: AnalysisRun) {
  const runId = run?.id ?? '';
  // Read again when the run ends, realtime or not: what it published is known then.
  const key = [...keys.analysisProgress(projectId, sourceId, runId), run?.status ?? ''];
  const running = run?.status === 'running';
  const steps = useRealtimeQuery(projectId, 'analysis_progress', key, runId, !!run);
  const record = useRealtimeQuery(projectId, 'analysis', key, runId, !!run);
  // A candidate applied or discarded later changes what the run's knowledge is.
  const knowledge = useRealtimeQuery(projectId, 'knowledge', key, '', !!run && !running);
  const live = combineLive(running ? [steps, record] : [record, knowledge]);
  return useQuery({
    queryKey: key,
    queryFn: () => analysesApi.progress(projectId, sourceId, runId),
    enabled: !!run,
    // An older API without the route, or a run gone: the run's own counters are said.
    retry: false,
    refetchInterval: (query) =>
      query.state.status === 'error'
        ? false
        : liveInterval(live, running, running ? refetchWhile(true) : false),
  });
}

/**
 * The analysis run that made a proposal: the one it names, or, for a proposal recorded
 * before runs were named, the source's latest analysis that published knowledge (each
 * re-analysis replaces the proposals, so theirs are that run's).
 */
export function useProposingAnalysis(projectId: string, sourceId: string, runId: string | null) {
  // The run it names, by its id: it may be older than the latest page of runs.
  const named = useQuery({
    queryKey: [...keys.analyses(projectId, sourceId), runId],
    queryFn: () => analysesApi.get(projectId, sourceId, runId!),
    enabled: runId !== null,
    staleTime: Infinity,
  });
  const latest = useQuery({
    queryKey: keys.analyses(projectId, sourceId),
    queryFn: () => analysesApi.list(projectId, sourceId),
    enabled: runId === null,
    select: (data) =>
      data.analyses.find((run) => run.status === 'succeeded' && run.knowledge_version !== null),
  });
  return runId !== null ? named : latest;
}

export function AnalysisProgress({
  projectId,
  sourceId,
  canEdit,
  source,
  budget,
  preparation,
  onOpenTable,
}: {
  projectId: string;
  sourceId: string;
  canEdit: boolean;
  /** File sources also show the import stage before profiling. */
  source?: Source;
  /** What the next run may scan: said beside the button that starts it. */
  budget?: AnalysisBudget;
  preparation?: SourceContextStep;
  /** Opens a table of the list (`database.table`) where its columns and sample are. */
  onOpenTable?: (id: string) => void;
}) {
  const { t } = useTranslation(['sources', 'common']);
  const queryClient = useQueryClient();
  const [rawError, setRawError] = useState<{ table: string; message: string } | null>(null);
  const latest = useLatestAnalysis(projectId, sourceId);
  const start = useMutation({
    mutationFn: () => analysesApi.start(projectId, sourceId),
    onSettled: () =>
      queryClient.invalidateQueries({ queryKey: keys.analyses(projectId, sourceId) }),
  });
  const files = importFiles(source);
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
  const progress = useAnalysisProgress(projectId, sourceId, run).data;

  const stages: Stage[] = files ? ['import', ...RUN_STAGES] : RUN_STAGES;
  const states = stages.map((stage): StageState => {
    if (stage === 'import') {
      if (importing) return 'active';
      return files?.some((f) => f.status === 'failed') && !run ? 'failed' : 'done';
    }
    return importing ? 'waiting' : runStageState(run, stage);
  });
  const total = stages.reduce((sum, stage) => sum + WEIGHT[stage], 0);
  // A stage with nothing to count against adds nothing until it is done: the bar never
  // runs ahead of what was recorded.
  const fraction =
    stages.reduce(
      (sum, stage, i) =>
        sum + WEIGHT[stage] * (stageFraction(stage, states[i], run, files, progress) ?? 0),
      0,
    ) / total;
  const activeIndex = states.findIndex((s) => s === 'active' || s === 'failed');
  const status = importing ? 'running' : run?.status;
  const startedAt = run?.started_at ?? source?.updated_at;
  const problems = run?.tables.filter((table) => table.status !== 'profiled') ?? [];
  const preparationCount = preparation?.required ? 1 : 0;
  const waitingForPreparation = !run && !importing && preparation?.blocksAnalysis;
  const stepNumber = (index: number) => index + 1 + preparationCount;
  const preparationStep = preparation?.required && (
    <li className="pipeline-context" data-state={preparation.state}>
      <span className="pipeline-mark" aria-hidden="true">
        {preparation.state === 'done' ? (
          <Check size={15} />
        ) : preparation.state === 'failed' ? (
          <X size={15} />
        ) : (
          1
        )}
      </span>
      <strong>{preparation.title}</strong>
      <span className="pipeline-what">{preparation.description}</span>
      <span className="pipeline-result">{preparation.status}</span>
      {preparation.actions}
    </li>
  );

  return (
    <section className="analysis-progress" aria-label={t('analysis.label')}>
      <div className="analysis-hero" data-status={status ?? 'none'}>
        <div className="analysis-hero-head">
          <p className="analysis-status" data-status={status}>
            <span className="analysis-dot" aria-hidden="true" />
            <strong>
              {waitingForPreparation
                ? preparation.status
                : !status
                  ? latest.isPending
                    ? t('common:loading')
                    : t('analysis.none')
                  : status === 'running'
                    ? activeIndex >= 0
                      ? t('analysis.runningStage', {
                          stage: t(`stage.${stages[activeIndex]}`),
                          step: stepNumber(activeIndex),
                          steps: stages.length + 1 + preparationCount,
                        })
                      : t('analysis.running')
                    : status === 'succeeded'
                      ? t('analysis.succeeded')
                      : t('analysis.failed')}
            </strong>
            {startedAt && (
              <span className="analysis-when">
                {running
                  ? t('analysis.elapsed', { time: sinceText(startedAt, now) })
                  : dateTime(new Date(run?.finished_at ?? startedAt))}
              </span>
            )}
          </p>
          {canEdit && (
            <div className="analysis-start">
              {preparation && !preparation.required && preparation.actions}
              {budget && (
                <span className="analysis-budget">
                  {t('analysis.budgetLine', {
                    budget: formatBudget(budget.bytes),
                    cost: formatUsd(estimatedUsd(budget.bytes)),
                  })}
                </span>
              )}
              <Button
                variant="secondary"
                onClick={() => start.mutate()}
                disabled={start.isPending || running || !!waitingForPreparation}
              >
                <RefreshCw size={15} aria-hidden="true" />
                {latest.data ? t('analysis.rerun') : t('analysis.start')}
              </Button>
            </div>
          )}
        </div>
        {status && (
          <div
            className="analysis-bar"
            role="progressbar"
            aria-label={t('analysis.progress')}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={Math.round(fraction * 100)}
          >
            <span style={{ width: `${Math.round(fraction * 100)}%` }} />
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
      {(status || preparationCount > 0) && (
        <ol
          className="analysis-pipeline"
          aria-label={t('analysis.label')}
          style={{ ['--pipeline-stages' as string]: stages.length + preparationCount }}
        >
          {preparationStep}
          {stages.map((stage, index) => {
            const state = states[index];
            const part = stageFraction(stage, state, run, files, progress);
            return (
              <li key={stage} data-state={state}>
                <span className="pipeline-mark" aria-hidden="true">
                  {state === 'done' ? (
                    <Check size={15} />
                  ) : state === 'failed' ? (
                    <X size={15} />
                  ) : (
                    stepNumber(index)
                  )}
                </span>
                <strong>{t(`stage.${stage}`)}</strong>
                <span className="pipeline-what">{t(`analysis.steps.${stage}`)}</span>
                {state === 'active' && (
                  <span
                    className="pipeline-bar"
                    data-indeterminate={part === null || undefined}
                    aria-hidden="true"
                  >
                    <span
                      style={part === null ? undefined : { width: `${Math.round(part * 100)}%` }}
                    />
                  </span>
                )}
                <span className="pipeline-result">
                  {state === 'waiting' ? '' : stageResult(stage, state, run, files, progress)}
                </span>
              </li>
            );
          })}
          <li
            className="pipeline-complete"
            data-state={status === 'succeeded' ? 'done' : 'waiting'}
          >
            <span className="pipeline-mark" aria-hidden="true">
              {status === 'succeeded' ? <Check size={15} /> : stages.length + 1 + preparationCount}
            </span>
            <strong>{t('stage.done')}</strong>
          </li>
        </ol>
      )}
      {run?.error && (
        <p className="form-error" role="alert">
          {jobError(run.error)}
        </p>
      )}
      {(preparation?.documents ||
        files ||
        (!importing && (catalog.data?.tables.length ?? 0) > 0)) && (
        <AnalysisFlow
          tables={
            importing
              ? []
              : (catalog.data?.tables ?? []).map((table) => `${table.database}.${table.name}`)
          }
          run={run}
          files={files}
          documents={preparation?.documents}
          onOpenTable={onOpenTable}
        />
      )}
      {problems.length > 0 && (
        <details className="analysis-problems">
          <summary>
            <AlertTriangle size={15} aria-hidden="true" />
            <strong>{t('analysis.problems')}</strong>
            <span className="analysis-problem-count">{problems.length}</span>
            <ChevronDown className="analysis-problem-chevron" size={15} aria-hidden="true" />
          </summary>
          <ul>
            {problems.map((table) => (
              <li key={`${table.database}.${table.table}`} data-status={table.status}>
                <div className="analysis-problem-title">
                  <code>{table.table}</code>
                  <span>{t(`analysis.tableStatus.${table.status}`)}</span>
                </div>
                <span>{explain(table.status, table.error)}</span>
                {table.error && (
                  <Button
                    variant="secondary"
                    className="analysis-error-button"
                    onClick={() =>
                      setRawError({
                        table: `${table.database}.${table.table}`,
                        message: table.error,
                      })
                    }
                  >
                    {t('analysis.rawError')}
                  </Button>
                )}
              </li>
            ))}
          </ul>
        </details>
      )}
      <Dialog
        open={rawError !== null}
        title={t('analysis.rawError')}
        onClose={() => setRawError(null)}
        wide
        className="analysis-error-dialog"
      >
        {rawError && (
          <div className="analysis-error-content">
            <code>{rawError.table}</code>
            <pre className="analysis-error-text" tabIndex={0} aria-label={t('analysis.rawError')}>
              {jobError(rawError.message)}
            </pre>
          </div>
        )}
      </Dialog>
    </section>
  );
}
