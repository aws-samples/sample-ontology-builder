import { useQuery } from '@tanstack/react-query';
import { collectionApi, collectionKeys } from '../../lib/document-collections';
import { liveInterval } from '../../lib/realtime';
import { useRealtimeQuery } from '../../lib/useRealtime';
import { webApi, webKeys, webWorking } from '../../lib/web-sources';

export function useCollections(projectId: string, enabled = true) {
  const live = useRealtimeQuery(
    projectId,
    'document_collection',
    collectionKeys.all(projectId),
    '',
    enabled,
    false,
  );
  return useQuery({
    queryKey: collectionKeys.all(projectId),
    queryFn: ({ signal }) => collectionApi.list(projectId, signal),
    enabled: enabled && live !== 'connecting',
    refetchInterval: (query) => {
      const running =
        query.state.data?.collections?.some((c) =>
          ['preparing', 'analyzing'].includes(c.import.phase),
        ) ?? false;
      return liveInterval(live, running, running ? 3000 : false);
    },
  });
}

export function useWebSources(projectId: string, enabled = true) {
  return useQuery({
    queryKey: webKeys.all(projectId),
    queryFn: ({ signal }) => webApi.list(projectId, signal),
    enabled,
    refetchInterval: (query) => (query.state.data?.sources?.some(webWorking) ? 3000 : false),
  });
}
