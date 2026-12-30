import { useQuery } from '@tanstack/react-query';
import { knowledgeApi, type KnowledgeSnapshot } from '../../lib/knowledge';
import { keys } from '../../lib/query-keys';
import type { Question } from '../../lib/questions';

/** The knowledge an answer was counted with: the project's own, or the version it had then,
 * read once its details are open. Read again when what its reader may see has changed. */
export function useAnswerKnowledge({
  projectId,
  question,
  current,
  open,
  accessEpoch,
}: {
  projectId: string;
  question: Question | undefined;
  current: KnowledgeSnapshot | undefined;
  open: boolean;
  accessEpoch: symbol;
}) {
  const version = question?.answer?.knowledge_version;
  const needed =
    open &&
    question?.status === 'answered' &&
    !question.withheld &&
    !question.cancel_requested &&
    version != null &&
    version !== current?.version;
  const read = useQuery({
    queryKey: [...keys.knowledge.at(projectId, version), accessEpoch],
    queryFn: ({ signal }) => knowledgeApi.version(projectId, version!, signal),
    enabled: needed,
    staleTime: 5 * 60_000,
    retry: false,
  });
  return {
    snapshot: needed ? read.data?.snapshot : current,
    knowledgeLoading: needed && read.isFetching,
    knowledgeFailed: needed && read.isError,
    onRetryKnowledge: () => void read.refetch(),
  };
}
