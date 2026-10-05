import { useQueries, useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, useState } from 'react';
import { analysesApi, type AnalysisRun } from './analyses';
import { keys } from './query-keys';

/** How often to look: often while something runs, now and then to notice a new run. */
export const refetchWhile = (running: boolean) => (running ? 3000 : 20000);

/**
 * The latest analysis of every source, kept fresh. When a run ends, what it changed
 * (knowledge, sources) is fetched again, and the new knowledge version is announced.
 */
export function useProjectActivity(projectId: string, sourceIds: string[]) {
  const queryClient = useQueryClient();
  const runs = useQueries({
    queries: sourceIds.map((sourceId) => ({
      queryKey: keys.analyses(projectId, sourceId),
      queryFn: () => analysesApi.list(projectId, sourceId),
      refetchInterval: (query: { state: { data?: { analyses: AnalysisRun[] } } }) =>
        refetchWhile(query.state.data?.analyses[0]?.status === 'running'),
      // The page is drawn again when a run's record changes, not each time one is looked at
      // (every 20 s for every source, a run or not).
      notifyOnChangeProps: ['data' as const],
    })),
  });
  const latest = runs.map((r) => r.data?.analyses[0]).filter((r): r is AnalysisRun => !!r);
  const running = latest.filter((r) => r.status === 'running');
  const [finished, setFinished] = useState<AnalysisRun | null>(null);
  const seen = useRef(new Map<string, AnalysisRun['status']>());
  const statuses = latest.map((r) => `${r.id}:${r.status}`).join(',');

  useEffect(() => {
    for (const run of latest) {
      const before = seen.current.get(run.id);
      seen.current.set(run.id, run.status);
      if (before === 'running' && run.status !== 'running') {
        void queryClient.invalidateQueries({ queryKey: keys.knowledge.all(projectId) });
        void queryClient.invalidateQueries({ queryKey: keys.sources(projectId) });
        setFinished(run);
      }
    }
    // `statuses` stands for `latest`, which is a new array on every render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [statuses, projectId, queryClient]);

  useEffect(() => {
    if (!finished) return;
    const timer = setTimeout(() => setFinished(null), 8000);
    return () => clearTimeout(timer);
  }, [finished]);

  return { running, finished, dismiss: () => setFinished(null) };
}
