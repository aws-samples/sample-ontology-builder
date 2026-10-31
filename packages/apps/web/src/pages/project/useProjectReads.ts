import { useCollections, useWebSources } from '../documents/useDocumentLibrary';
import { useQuery } from '@tanstack/react-query';
import { isAbsent } from '../../components/LoadError';
import { fallthroughsApi } from '../../lib/fallthroughs';
import { knowledgeApi } from '../../lib/knowledge';
import { projectsApi } from '../../lib/projects';
import { keys } from '../../lib/query-keys';
import { sourcesApi } from '../../lib/sources';
import { useDocuments } from '../documents/DocumentsView';
import { useKnowledgeRead } from '../../lib/useKnowledge';

/**
 * What the project page reads: the project, its sources, knowledge, documents, changes,
 * versions and recent reach, and for editors the questions the QuerySpec passed on.
 * Project access gates the page; secondary reads keep their own loading and error states.
 */
export function useProjectReads(projectId: string) {
  const { query: knowledge, realtime: knowledgeRealtime } = useKnowledgeRead(projectId);
  const project = useQuery({
    queryKey: keys.projectDetail(projectId),
    enabled: knowledgeRealtime !== 'connecting',
    queryFn: ({ signal }) => projectsApi.get(projectId, signal),
  });
  const sources = useQuery({
    queryKey: keys.sources(projectId),
    queryFn: ({ signal }) => sourcesApi.list(projectId, signal),
    enabled: project.isSuccess,
  });
  const documents = useDocuments(projectId);
  const collections = useCollections(projectId, project.isSuccess);
  const webSources = useWebSources(projectId, project.isSuccess);
  const canImprove = project.data !== undefined && project.data.role !== 'viewer';
  // Questions the QuerySpec passed on: editors see what it should learn next.
  const passedOn = useQuery({
    queryKey: keys.fallthroughs(projectId),
    queryFn: ({ signal }) => fallthroughsApi.report(projectId, false, signal),
    enabled: canImprove,
  });
  const changes = useQuery({
    queryKey: keys.knowledge.changes(projectId),
    queryFn: ({ signal }) => knowledgeApi.changes(projectId, signal),
    enabled: project.isSuccess,
  });
  const recent = useQuery({
    queryKey: keys.knowledge.recent(projectId),
    queryFn: ({ signal }) => knowledgeApi.recent(projectId, 7, signal),
    enabled: project.isSuccess,
  });
  const versions = useQuery({
    queryKey: keys.knowledge.versions(projectId),
    queryFn: ({ signal }) => knowledgeApi.versions(projectId, signal),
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
    webSources,
    passedOn,
    changes,
    recent,
    versions,
    role: project.data?.role ?? 'viewer',
    canImprove,
    arriving,
    panelLoading,
    knowledgeRealtime,
    failed,
  };
}
