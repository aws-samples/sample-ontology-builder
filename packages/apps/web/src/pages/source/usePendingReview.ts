import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { knowledgeApi, type Impact } from '../../lib/knowledge';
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
 * Reviewing the change sets waiting for an editor: which are explicitly chosen,
 * whether what they would do allows applying, applying
 * the chosen ones together as one version, and withdrawing one.
 */
export function usePendingReview(projectId: string, origin?: string) {
  const queryClient = useQueryClient();
  const all = usePendingChanges(projectId);
  const pending = origin ? all.data?.filter((c) => c.origin === origin) : all.data;
  const [selection, setSelection] = useState<Set<string>>(new Set());
  const [allowedFor, setAllowedFor] = useState<string | null>(null);
  const [read, setRead] = useState<Impact | null>(null);
  const settle = () => {
    void queryClient.invalidateQueries({ queryKey: keys.knowledge.all(projectId) });
  };
  const apply = useMutation({
    mutationFn: (ids: string[]) =>
      knowledgeApi.applyTogether(
        projectId,
        ids,
        read
          ? {
              base_version: read.base_version,
              impact_token: read.impact_token,
            }
          : undefined,
      ),
    onSettled: settle,
  });
  const discard = useMutation({
    mutationFn: (id: string) => knowledgeApi.discardChange(projectId, id),
    onSettled: settle,
  });
  const chosen = chosenOf(pending ?? [], selection);
  const signature = JSON.stringify((pending ?? []).filter((c) => selection.has(c.id)));
  const toggle = (id: string) => setSelection((current) => toggled(current, id));
  return {
    pending: pending ?? [],
    loading: all.isPending,
    chosen,
    isChosen: (id: string) => selection.has(id),
    toggle,
    chooseAll: () => setSelection(new Set((pending ?? []).map((c) => c.id))),
    chooseNone: () => setSelection(new Set()),
    signature,
    allowed: allowedFor === signature,
    setAllowed: (allowed: boolean) => setAllowedFor(allowed ? signature : null),
    setRead,
    apply: () => apply.mutate(chosen),
    withdraw: (id: string) => discard.mutate(id),
    busy: apply.isPending || discard.isPending,
    error: (apply.error ?? discard.error)?.message ?? null,
  };
}
