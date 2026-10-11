import type { AnalysisProgressRead, AnalysisRun, AnalysisStep } from './analyses';

export type RunStage = 'profile' | 'link' | 'interpret' | 'publish';
export type Phase = AnalysisStep['phase'];

/** What the publish stage does, in the order the worker does it (application/analysis/progress.py). */
export const PUBLISH_PHASES = [
  'assemble',
  'partition_lag',
  'verify_metrics',
  'verify_keys',
  'time_semantics',
  'scope_values',
  'verify_exclusions',
  'verify_identities',
  'row_identities',
  'verify_changes',
  'definition_pairs',
  'publish',
] as const satisfies readonly Phase[];
export type PublishPhase = (typeof PUBLISH_PHASES)[number];

export type StageProgress = {
  /** 0 to 1 when there is a total to count against; null when there is none (no made-up half). */
  fraction: number | null;
  /** Tables read or interpreted, or publish steps finished, out of `total`. */
  done?: number;
  total?: number;
  /** Queries the stage has run so far, where it has no total of tables. */
  queries?: number;
  /** The publish step under way. */
  phase?: PublishPhase;
};

const settled = (step: AnalysisStep) => step.completed + step.failed;

function tables(
  stage: 'profile' | 'interpret',
  step: AnalysisStep | undefined,
  run: AnalysisRun,
): StageProgress {
  if (step?.total) {
    const done = Math.min(settled(step), step.total);
    return { fraction: done / step.total, done, total: step.total };
  }
  // A run its worker did not observe still counts its tables on the run itself.
  const done = stage === 'profile' ? run.profiled_done : run.interpreted_done;
  return run.table_count
    ? { fraction: Math.min(done, run.table_count) / run.table_count, done, total: run.table_count }
    : { fraction: null };
}

/** How far one of the run's stages is, from what was recorded: never a guess. */
export function stageProgress(
  stage: RunStage,
  run: AnalysisRun,
  progress: AnalysisProgressRead | undefined,
): StageProgress {
  const observed = progress?.run_id === run.id && progress.observed ? progress.steps : [];
  const step = (phase: Phase) => observed.find((s) => s.phase === phase);
  if (stage === 'profile' || stage === 'interpret') return tables(stage, step(stage), run);
  if (stage === 'link') {
    const link = step('link');
    return link ? { fraction: null, queries: link.completed } : { fraction: null };
  }
  const steps = PUBLISH_PHASES.flatMap((phase) => {
    const found = step(phase);
    return found ? [{ phase, found }] : [];
  });
  if (!steps.length) return { fraction: null };
  const done = steps.filter((s) => s.found.state === 'completed').length;
  // Between two steps none is under way: only how many are done is said.
  const current = steps.find((s) => s.found.state !== 'completed');
  return {
    fraction: done / PUBLISH_PHASES.length,
    done,
    total: PUBLISH_PHASES.length,
    phase: current?.phase,
    queries: current?.found.unit === 'queries' ? current.found.completed : undefined,
  };
}
