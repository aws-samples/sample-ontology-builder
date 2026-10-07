import { useQuery } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import { isAbsent } from '../../components/LoadError';
import { fallthroughsApi } from '../../lib/fallthroughs';
import { knowledgeApi } from '../../lib/knowledge';
import { projectsApi } from '../../lib/projects';
import { keys } from '../../lib/query-keys';
import { sourcesApi } from '../../lib/sources';
import { useDocuments } from '../documents/DocumentsView';
import { useKnowledge } from '../source/KnowledgeView';

/** How long a project, once read, waits for what shapes its page before coming in anyway. */
const ARRIVAL_WAIT_MS = 4000;

/**
 * What the project page reads: the project, its sources, knowledge, documents, changes,
 * versions and recent reach, and for editors the questions the QuerySpec passed on; when
 * the page comes in whole (`arriving` until then), and which of the reads failed.
 */
export function useProjectReads(projectId: string) {
  const [arrivedAt, setArrivedAt] = useState<string | null>(null);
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

  // The page is laid out at once, in its final places, and comes in whole once what
  // shapes it is read: shown piece by piece, the panel and the conversation would each
  // jump as their reads came in. Meanwhile only the mark at its head draws itself. Each
  // read once, answered or failed; one asked again (no knowledge yet, asked again) is
  // pending again, and must not take the page away. One that hangs is not waited for
  // past ARRIVAL_WAIT_MS: the page comes in, and that read fills in when it comes.
  const shaping =
    project.isSuccess &&
    ([sources, knowledge, documents, changes, versions, recent].some((q) => !q.isFetched) ||
      (canImprove && !passedOn.isFetched));
  const arriving = project.isPending || (arrivedAt !== projectId && shaping);
  if (project.isSuccess && !shaping && arrivedAt !== projectId) setArrivedAt(projectId);
  const waitingOn = project.isSuccess && arrivedAt !== projectId ? projectId : null;
  useEffect(() => {
    if (!waitingOn) return;
    const id = setTimeout(() => setArrivedAt(waitingOn), ARRIVAL_WAIT_MS);
    return () => clearTimeout(id);
  }, [waitingOn]);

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
    passedOn,
    changes,
    recent,
    versions,
    role: project.data?.role ?? 'viewer',
    canImprove,
    arriving,
    failed,
  };
}
