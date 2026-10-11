import type { AnalysisRun } from './analyses';

/** Where a table is on its way into the knowledge. */
export type FlowColumn = 'catalog' | 'read' | 'interpreted' | 'knowledge';
export const FLOW_COLUMNS: FlowColumn[] = ['catalog', 'read', 'interpreted', 'knowledge'];

export type FlowTable = {
  id: string;
  column: FlowColumn;
  failed: boolean;
  /** A read or an interpretation that failed stays at that step. */
  status?: 'failed' | 'skipped_budget';
};

const STAGES = ['profile', 'link', 'interpret', 'publish'];

/**
 * Each table of a source, where the analysis has taken it: still in the catalog, read
 * (profiled), interpreted, or in the knowledge. Workers report IDs before the final
 * results arrive. Older runs only counted interpretations, so those fall back to a
 * fixed order among the tables read; the knowledge holds them once the run
 * has published a version. A table the run could not read is read, and failed, and goes
 * no further.
 */
export function flowOf(tables: string[], run: AnalysisRun | undefined): FlowTable[] {
  const ids = [...tables].sort();
  if (!run) return ids.map((id) => ({ id, column: 'catalog', failed: false }));
  const results = new Map(run.tables.map((t) => [`${t.database}.${t.table}`, t.status]));
  const profiled = new Set([...results.keys(), ...(run.profiled_tables ?? [])]);
  const failed = (id: string) => {
    const status = results.get(id);
    return status === 'failed' || status === 'skipped_budget';
  };
  const done = run.status === 'succeeded';
  const at = done ? STAGES.length : Math.max(0, STAGES.indexOf(run.stage));
  const readable = ids.filter((id) => profiled.has(id) && !failed(id));
  const interpreted = new Set(
    run.interpreted_tables ??
      (at > STAGES.indexOf('interpret')
        ? readable
        : at === STAGES.indexOf('interpret')
          ? readable.slice(0, run.interpreted_done)
          : []),
  );
  const candidate =
    run.knowledge_status === 'candidate' ||
    run.knowledge_status === 'discarded' ||
    Boolean(run.held_candidate) ||
    (run.knowledge_status == null && run.candidate === true);
  const published = done && run.knowledge_version !== null && !candidate;
  return ids.map((id) => {
    if (!profiled.has(id)) return { id, column: 'catalog', failed: false };
    if (failed(id)) {
      return { id, column: 'read', failed: true, status: results.get(id) as FlowTable['status'] };
    }
    // interpreted_tables counts attempted tables too. In particular a model failure
    // can retain earlier knowledge; that does not make this attempt successful.
    if (Object.hasOwn(run.failed_tables ?? {}, id)) {
      return { id, column: 'interpreted', failed: true, status: 'failed' };
    }
    if (!interpreted.has(id)) return { id, column: 'read', failed: false };
    return { id, column: published ? 'knowledge' : 'interpreted', failed: false };
  });
}
