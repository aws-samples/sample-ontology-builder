import { useQuery } from '@tanstack/react-query';
import { agentTurns } from './agentChat';
import { keys } from './query-keys';

/** Advisory only: the POST still owns admission and handles races with other tabs. */
export function useAgentAvailability(
  projectId: string,
  conversationId: string | null,
  enabled: boolean,
) {
  const read = useQuery({
    queryKey: [...keys.agentAvailability(projectId), conversationId],
    queryFn: ({ signal }) => agentTurns.availability(projectId, signal),
    enabled,
    staleTime: 0,
    retry: false,
    refetchOnMount: 'always',
    refetchOnWindowFocus: true,
    refetchOnReconnect: true,
    // No idle polling. A known occupied slot is checked until it is free.
    refetchInterval: (query) => (query.state.data?.busy && !query.state.error ? 5000 : false),
  });
  return {
    // Reopening a cached conversation needs a current server answer. An old flag or
    // unavailable advisory endpoint must not trap a draft behind an indefinite lock.
    busy: enabled && read.isFetchedAfterMount && !read.isError && read.data?.busy === true,
  };
}
