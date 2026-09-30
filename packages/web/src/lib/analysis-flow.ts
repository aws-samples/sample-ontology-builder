import type { AnalysisRun } from './analyses';

/** Where a table is on its way into the knowledge. */
export type FlowColumn = 'catalog' | 'read' | 'interpreted' | 'knowledge';
export const FLOW_COLUMNS: FlowColumn[] = ['catalog', 'read', 'interpreted', 'knowledge'];

export type FlowTable = {
  id: string;
  column: FlowColumn;
  failed: boolean;
  /** Why it could not be read (the run's status for it), when it failed. */
  status?: 'failed' | 'skipped_budget';
};

const STAGES = ['profile', 'link', 'interpret', 'publish'];

/**
 * Each table of a source, where the analysis has taken it: still in the catalog, read
 * (profiled), interpreted, or in the knowledge. Only what the run says: the tables read
 * are named by the run; how many were interpreted is a count, so that many of the tables
 * read are shown as interpreted, in a fixed order; the knowledge holds them once the run
 * has published a version. A table the run could not read is read, and failed, and goes
 * no further.
 */
export function flowOf(tables: string[], run: AnalysisRun | undefined): FlowTable[] {
  const ids = [...tables].sort();
  if (!run) return ids.map((id) => ({ id, column: 'catalog', failed: false }));
  const results = new Map(run.tables.map((t) => [`${t.database}.${t.table}`, t.status]));
  const failed = (id: string) => {
    const status = results.get(id);
    return status === 'failed' || status === 'skipped_budget';
  };
  const done = run.status === 'succeeded';
  const at = done ? STAGES.length : Math.max(0, STAGES.indexOf(run.stage));
  const readable = ids.filter((id) => results.has(id) && !failed(id));
  const interpreted = new Set(
    at > STAGES.indexOf('interpret')
      ? readable
      : at === STAGES.indexOf('interpret')
        ? readable.slice(0, run.interpreted_done)
        : [],
  );
  const published = done && run.knowledge_version !== null;
  return ids.map((id) => {
    if (!results.has(id)) return { id, column: 'catalog', failed: false };
    if (failed(id)) {
      return { id, column: 'read', failed: true, status: results.get(id) as FlowTable['status'] };
    }
    if (!interpreted.has(id)) return { id, column: 'read', failed: false };
    return { id, column: published ? 'knowledge' : 'interpreted', failed: false };
  });
}
