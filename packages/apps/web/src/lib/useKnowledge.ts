import { useQuery } from '@tanstack/react-query';
import { isAbsent } from '../components/LoadError';
import { knowledgeApi } from './knowledge';
import { keys } from './query-keys';
import { useRealtimeQuery } from './useRealtime';

export function useKnowledge(projectId: string) {
  return useKnowledgeRead(projectId).query;
}

/** The initial realtime authority can reset reads made before its acknowledgement. */
export function useKnowledgeRead(projectId: string) {
  // Translation and graph completion can update knowledge after analysis has finished.
  const realtime = useRealtimeQuery(
    projectId,
    'knowledge',
    keys.knowledge.all(projectId),
    '',
    true,
    false,
  );
  const query = useQuery({
    queryKey: keys.knowledge.active(projectId),
    queryFn: async ({ signal }) => {
      try {
        return await knowledgeApi.active(projectId, signal);
      } catch (error) {
        // No publication yet is a loaded empty state, not a failed request that
        // switches back to first-load placeholders whenever it is invalidated.
        if (isAbsent(error)) return null;
        throw error;
      }
    },
    enabled: realtime !== 'connecting',
    retry: false,
    // The whole snapshot, and what is drawn from it (the concept graph, its layout): read
    // again when a change or a finished run invalidates it, not each time the tab is
    // looked at again after a short while.
    staleTime: (query) => (query.state.data === null ? 15_000 : 5 * 60_000),
  });
  return { query, realtime };
}
