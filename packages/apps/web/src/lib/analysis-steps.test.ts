import { expect, test } from 'vitest';
import type { AnalysisProgressRead, AnalysisRun, AnalysisStep } from './analyses';
import { PUBLISH_PHASES, stageProgress } from './analysis-steps';

const run = (over: Partial<AnalysisRun> = {}): AnalysisRun =>
  ({
    id: 'r1',
    status: 'running',
    stage: 'profile',
    table_count: 4,
    profiled_done: 1,
    interpreted_done: 0,
    ...over,
  }) as AnalysisRun;
const step = (phase: AnalysisStep['phase'], over: Partial<AnalysisStep> = {}): AnalysisStep => ({
  phase,
  unit: 'queries',
  state: 'running',
  total: null,
  started: 0,
  completed: 0,
  failed: 0,
  revision: 1,
  updated_at: '2026-10-12T00:00:00Z',
  ...over,
});
const progress = (steps: AnalysisStep[], over: Partial<AnalysisProgressRead> = {}) =>
  ({
    run_id: 'r1',
    status: 'running',
    observed: steps.length > 0,
    steps,
    ...over,
  }) as AnalysisProgressRead;

test('tables read and interpreted are counted against the recorded total, failures included', () => {
  const at = progress([
    step('profile', { unit: 'tables', total: 4, completed: 2, failed: 1, state: 'completed' }),
    step('interpret', { unit: 'tables', total: 4, completed: 1 }),
  ]);
  expect(stageProgress('profile', run(), at)).toEqual({ fraction: 0.75, done: 3, total: 4 });
  expect(stageProgress('interpret', run(), at)).toEqual({ fraction: 0.25, done: 1, total: 4 });
});

test('a run its worker did not observe counts its tables on the run, and has no half anywhere', () => {
  const old = progress([]);
  expect(stageProgress('profile', run(), old)).toEqual({ fraction: 0.25, done: 1, total: 4 });
  expect(stageProgress('link', run(), old)).toEqual({ fraction: null });
  expect(stageProgress('publish', run(), old)).toEqual({ fraction: null });
  expect(stageProgress('interpret', run({ table_count: 0 }), undefined)).toEqual({
    fraction: null,
  });
});

test('relationships have no total: their queries are said, never a share', () => {
  const at = progress([step('link', { completed: 7 })]);
  expect(stageProgress('link', run({ stage: 'link' }), at)).toEqual({ fraction: null, queries: 7 });
});

test('publish counts its finished steps and names the one under way', () => {
  const at = progress([
    step('assemble', { unit: 'version', state: 'completed', completed: 1 }),
    step('partition_lag', { state: 'completed', completed: 3 }),
    step('verify_metrics', { completed: 5 }),
  ]);
  expect(stageProgress('publish', run({ stage: 'publish' }), at)).toEqual({
    fraction: 2 / PUBLISH_PHASES.length,
    done: 2,
    total: 12,
    phase: 'verify_metrics',
    queries: 5,
  });
  // Between two steps: what is done, and none named.
  const between = progress([
    step('assemble', { unit: 'version', state: 'completed' }),
    step('partition_lag', { state: 'completed' }),
  ]);
  expect(stageProgress('publish', run({ stage: 'publish' }), between)).toMatchObject({
    done: 2,
    phase: undefined,
  });
});

test("another run's progress (an earlier read) is not this run's", () => {
  const at = progress([step('link', { completed: 7 })], { run_id: 'r0' });
  expect(stageProgress('link', run({ stage: 'link' }), at)).toEqual({ fraction: null });
});
