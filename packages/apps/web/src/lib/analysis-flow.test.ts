import { expect, test } from 'vitest';
import type { AnalysisRun } from './analyses';
import { flowOf } from './analysis-flow';

const tables = ['db.c', 'db.a', 'db.b', 'db.d'];
const run = (over: Partial<AnalysisRun>): AnalysisRun =>
  ({
    status: 'running',
    stage: 'profile',
    tables: [],
    interpreted_done: 0,
    knowledge_version: null,
    ...over,
  }) as AnalysisRun;
const read = (...names: [string, string][]) =>
  names.map(([table, status]) => ({ database: 'db', table, status, scanned_bytes: 0, error: '' }));
const columns = (flow: ReturnType<typeof flowOf>) =>
  Object.fromEntries(flow.map((f) => [f.id, `${f.column}${f.failed ? '!' : ''}`]));

test('before any run every table is in the catalog', () => {
  expect(columns(flowOf(tables, undefined))).toEqual({
    'db.a': 'catalog',
    'db.b': 'catalog',
    'db.c': 'catalog',
    'db.d': 'catalog',
  });
});

test('worker IDs move the actual tables before final table results arrive', () => {
  const progress = run({
    stage: 'interpret',
    profiled_done: 3,
    interpreted_done: 1,
    profiled_tables: ['db.a', 'db.b', 'db.c'],
    interpreted_tables: ['db.c'],
    tables: [],
  });
  expect(columns(flowOf(tables, progress))).toEqual({
    'db.a': 'read',
    'db.b': 'read',
    'db.c': 'interpreted',
    'db.d': 'catalog',
  });
});

test('progress matches full table IDs and does not move tables from another database', () => {
  expect(
    columns(
      flowOf(['db.a', 'other.a'], run({ profiled_tables: ['other.a'], interpreted_tables: [] })),
    ),
  ).toEqual({ 'db.a': 'catalog', 'other.a': 'read' });
});

test('the tables read are the ones the run names, a table it could not read going no further', () => {
  const profiling = run({
    tables: read(['a', 'profiled'], ['b', 'failed']) as AnalysisRun['tables'],
  });
  expect(columns(flowOf(tables, profiling))).toEqual({
    'db.a': 'read',
    'db.b': 'read!',
    'db.c': 'catalog',
    'db.d': 'catalog',
  });
});

test('as many as the run has interpreted are interpreted, and the knowledge holds them once published', () => {
  const all = read(['a', 'profiled'], ['b', 'profiled'], ['c', 'partial'], ['d', 'skipped_budget']);
  const interpreting = run({
    stage: 'interpret',
    interpreted_done: 2,
    tables: all as AnalysisRun['tables'],
  });
  expect(columns(flowOf(tables, interpreting))).toEqual({
    'db.a': 'interpreted',
    'db.b': 'interpreted',
    'db.c': 'read',
    'db.d': 'read!',
  });
  const published = run({
    status: 'succeeded',
    stage: 'publish',
    knowledge_version: 4,
    tables: all as AnalysisRun['tables'],
  });
  expect(columns(flowOf(tables, published))).toEqual({
    'db.a': 'knowledge',
    'db.b': 'knowledge',
    'db.c': 'knowledge',
    'db.d': 'read!',
  });
});
