import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { knowledgeApi } from '../../lib/knowledge';
import { keys } from '../../lib/query-keys';
import { chosenOf, toggled } from './pending-changes';

/** The change sets waiting for an editor. */
export function usePendingChanges(projectId: string) {
  return useQuery({
    queryKey: keys.knowledge.changes(projectId),
    queryFn: () => knowledgeApi.changes(projectId),
    select: (data) => data.changes.filter((c) => c.status === 'pending'),
  });
}

/**
 * Reviewing the change sets waiting for an editor: which are chosen (everything waiting,
 * new arrivals too, until unticked), whether what they would do allows applying, applying
 * the chosen ones together as one version, and withdrawing one.
 */
export function usePendingReview(projectId: string, origin?: string) {
  const queryClient = useQueryClient();
  const all = usePendingChanges(projectId);
  const pending = origin ? all.data?.filter((c) => c.origin === origin) : all.data;
  const [left, setLeft] = useState<Set<string>>(new Set());
  const [allowed, setAllowed] = useState(false);
  const settle = () => {
    void queryClient.invalidateQueries({ queryKey: keys.knowledge.all(projectId) });
  };
  const apply = useMutation({
    mutationFn: (ids: string[]) => knowledgeApi.applyTogether(projectId, ids),
    onSettled: settle,
  });
  const discard = useMutation({
    mutationFn: (id: string) => knowledgeApi.discardChange(projectId, id),
    onSettled: settle,
  });
  const chosen = chosenOf(pending ?? [], left);
  const toggle = (id: string) => setLeft((current) => toggled(current, id));
  return {
    pending: pending ?? [],
    loading: all.isPending,
    chosen,
    isChosen: (id: string) => !left.has(id),
    toggle,
    allowed,
    setAllowed,
    apply: () => apply.mutate(chosen),
    withdraw: (id: string) => discard.mutate(id),
    busy: apply.isPending || discard.isPending,
    error: (apply.error ?? discard.error)?.message ?? null,
  };
}
