import i18n, { locale } from '../i18n';
import { request } from './api';
import type { components } from './api/schema.gen';

export type TableStatus = 'profiled' | 'partial' | 'skipped_budget' | 'failed';

export type TableResult = {
  database: string;
  table: string;
  status: TableStatus;
  scanned_bytes: number;
  error: string;
};

export type AnalysisRun = {
  id: string;
  source_id: string;
  status: 'running' | 'succeeded' | 'failed';
  stage: string;
  budget_bytes: number;
  scanned_bytes: number;
  table_count: number;
  profiled_done: number;
  interpreted_done: number;
  profiled_tables?: string[] | null;
  interpreted_tables?: string[] | null;
  tables: TableResult[];
  relationships: Record<string, number>;
  interpreted: number;
  metrics: number;
  // What of its tables the engine turned away, by kind: held from the previous version.
  unverified?: Record<string, number>;
  knowledge_version: number | null;
  knowledge_status?: string | null;
  candidate?: boolean;
  held_candidate?: string;
  failed_tables?: Record<string, string>;
  partial_tables?: Record<string, string>;
  started_at: string;
  finished_at: string | null;
  error: string;
};

const base = (projectId: string, sourceId: string) =>
  `/projects/${encodeURIComponent(projectId)}/sources/${encodeURIComponent(sourceId)}/analyses`;

export const analysesApi = {
  /** The source's latest runs, newest first: a page of them (knoria_api.analyses RUNS_PAGE),
   * `next` naming the older ones' page. */
  list: (projectId: string, sourceId: string, signal?: AbortSignal) =>
    request<{ analyses: AnalysisRun[]; next?: string | null }>(base(projectId, sourceId), {
      signal,
    }),
  /** The latest complete run record, without loading the source's full history. */
  latest: (projectId: string, sourceId: string, signal?: AbortSignal) =>
    request<{ analyses: AnalysisRun[]; next?: string | null }>(
      `${base(projectId, sourceId)}?limit=1`,
      { signal },
    ),
  /** One run, by its id: one older than the latest page too. */
  get: (projectId: string, sourceId: string, runId: string) =>
    request<AnalysisRun>(`${base(projectId, sourceId)}/${encodeURIComponent(runId)}`),
  start: (projectId: string, sourceId: string) =>
    request<AnalysisRun>(base(projectId, sourceId), { method: 'POST' }),
  /** A run's phases as its worker recorded them: small, apart from the history's pages. */
  progress: (projectId: string, sourceId: string, runId: string) =>
    request<AnalysisProgressRead>(
      `${base(projectId, sourceId)}/${encodeURIComponent(runId)}/progress`,
    ),
};

export type AnalysisProgressRead = components['schemas']['AnalysisProgress'];
export type AnalysisStep = components['schemas']['AnalysisStepProgress'];

const STAGES = ['queued', 'profile', 'link', 'interpret', 'publish'] as const;
type Stage = (typeof STAGES)[number];

/** "의미 해석 9/17" — where a running analysis is, in words. */
export function runProgress(run: AnalysisRun): string {
  const title = (STAGES as readonly string[]).includes(run.stage)
    ? i18n.t(`sources:stage.${run.stage as Stage}`)
    : run.stage;
  if (run.stage === 'profile') return `${title} ${run.profiled_done}/${run.table_count}`;
  if (run.stage === 'interpret') return `${title} ${run.interpreted_done}/${run.table_count}`;
  return title;
}

export function formatBytes(bytes: number): string {
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toLocaleString(locale(), { maximumFractionDigits: value < 10 && unit ? 1 : 0 })} ${units[unit]}`;
}
