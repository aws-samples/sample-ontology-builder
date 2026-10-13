import { collectionApi, collectionKeys } from '../../lib/document-collections';
import { useRealtimeQuery } from '../../lib/useRealtime';
import { liveInterval } from '../../lib/realtime';
import { useQuery } from '@tanstack/react-query';
import { isAbsent } from '../../components/LoadError';
import { fallthroughsApi } from '../../lib/fallthroughs';
import { knowledgeApi } from '../../lib/knowledge';
import { projectsApi } from '../../lib/projects';
import { keys } from '../../lib/query-keys';
import { sourcesApi } from '../../lib/sources';
import { useDocuments } from '../documents/DocumentsView';
import { useKnowledge } from '../source/KnowledgeView';

/**
 * What the project page reads: the project, its sources, knowledge, documents, changes,
 * versions and recent reach, and for editors the questions the QuerySpec passed on.
 * Project access gates the page; secondary reads keep their own loading and error states.
 */
export function useProjectReads(projectId: string) {
  const project = useQuery({
    queryKey: keys.projectDetail(projectId),
    queryFn: () => projectsApi.get(projectId),
  });
  const sources = useQuery({
    queryKey: keys.sources(projectId),
    queryFn: () => sourcesApi.list(projectId),
    enabled: project.isSuccess,
  });
  const knowledge = useKnowledge(projectId);
  const documents = useDocuments(projectId);
  const liveCollections = useRealtimeQuery(
    projectId,
    'document_collection',
    collectionKeys.all(projectId),
    '',
    project.isSuccess,
    false,
  );
  const collections = useQuery({
    queryKey: collectionKeys.all(projectId),
    queryFn: () => collectionApi.list(projectId),
    enabled: project.isSuccess,
    refetchInterval: (query) => {
      const running =
        query.state.data?.collections?.some((c) =>
          ['preparing', 'analyzing'].includes(c.import.phase),
        ) ?? false;
      return liveInterval(liveCollections, running, running ? 3000 : false);
    },
  });
  const canImprove = project.data !== undefined && project.data.role !== 'viewer';
  // Questions the QuerySpec passed on: editors see what it should learn next.
  const passedOn = useQuery({
    queryKey: keys.fallthroughs(projectId),
    queryFn: () => fallthroughsApi.report(projectId),
    enabled: canImprove,
  });
  const changes = useQuery({
    queryKey: keys.knowledge.changes(projectId),
    queryFn: () => knowledgeApi.changes(projectId),
    enabled: project.isSuccess,
  });
  const recent = useQuery({
    queryKey: keys.knowledge.recent(projectId),
    queryFn: () => knowledgeApi.recent(projectId),
    enabled: project.isSuccess,
  });
  const versions = useQuery({
    queryKey: keys.knowledge.versions(projectId),
    queryFn: () => knowledgeApi.versions(projectId),
    enabled: project.isSuccess,
  });

  // Only project access gates the conversation. Supporting panels fill their own slots.
  const arriving = project.isPending;
  const panelLoading = knowledge.isPending;

  // What the project is made of, when a read of it failed: said, with a way to read again,
  // rather than shown as a project with no data. No knowledge applied yet is not a failure.
  const failed: { error: Error | null; refetch: () => unknown }[] = [
    knowledge.isError && !isAbsent(knowledge.error) ? knowledge : null,
    ...[sources, documents, changes, versions, recent].filter((q) => q.isError),
  ].filter((q) => q !== null);

  return {
    project,
    sources,
    knowledge,
    documents,
    collections,
    passedOn,
    changes,
    recent,
    versions,
    role: project.data?.role ?? 'viewer',
    canImprove,
    arriving,
    panelLoading,
    failed,
  };
}
