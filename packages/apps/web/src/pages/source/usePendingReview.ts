import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useMemo, useState } from 'react';
import { knowledgeApi, reviewReading, type Impact } from '../../lib/knowledge';
import { keys } from '../../lib/query-keys';
import { collectionKeys } from '../../lib/document-collections';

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
  const { t } = useTranslation('review');
  const all = usePendingChanges(projectId);
  const pending = useMemo(
    () => (origin ? all.data?.filter((c) => c.origin === origin) : all.data),
    [all.data, origin],
  );
  const fingerprints = useMemo(
    () => new Map((pending ?? []).map((c) => [c.id, JSON.stringify(c)])),
    [pending],
  );
  const [selection, setSelection] = useState<Map<string, string>>(new Map());
  const [allowedFor, setAllowedFor] = useState<string | null>(null);
  const [read, setRead] = useState<Impact | null>(null);
  const settle = () => {
    void queryClient.invalidateQueries({ queryKey: keys.knowledge.all(projectId) });
    void queryClient.invalidateQueries({ queryKey: collectionKeys.all(projectId) });
  };
  const apply = useMutation({
    mutationFn: (ids: string[]) => {
      if (!read) throw new Error(t('needImpact'));
      return knowledgeApi.applyTogether(projectId, ids, reviewReading(read));
    },
    onSettled: settle,
  });
  const discard = useMutation({
    mutationFn: ({
      id,
      options,
    }: {
      id: string;
      options?: { remember: boolean; reason: string };
    }) => knowledgeApi.discardChange(projectId, id, options),
    onSettled: settle,
  });
  const chosenSets = (pending ?? []).filter((c) => selection.get(c.id) === fingerprints.get(c.id));
  const chosen = chosenSets.map((c) => c.id);
  const signature = JSON.stringify(chosenSets);
  const changed = (pending ?? []).filter(
    (c) => selection.has(c.id) && selection.get(c.id) !== fingerprints.get(c.id),
  ).length;
  const toggle = (id: string) =>
    setSelection((current) => {
      const next = new Map(current);
      const item = (pending ?? []).find((c) => c.id === id);
      if (!item) return next;
      const fingerprint = fingerprints.get(id)!;
      if (next.get(id) === fingerprint) next.delete(id);
      else next.set(id, fingerprint);
      return next;
    });
  return {
    pending: pending ?? [],
    loading: all.isPending,
    chosen,
    changed,
    isChosen: (id: string) => chosen.includes(id),
    toggle,
    chooseAll: (ids?: string[]) =>
      setSelection(
        new Map(
          (pending ?? [])
            .filter((c) => !ids || ids.includes(c.id))
            .map((c) => [c.id, fingerprints.get(c.id)!]),
        ),
      ),
    chooseNone: () => setSelection(new Map()),
    signature,
    allowed: allowedFor === signature,
    setAllowed: (allowed: boolean) => setAllowedFor(allowed ? signature : null),
    setRead,
    apply: () => apply.mutate(chosen),
    withdraw: (id: string, options?: { remember: boolean; reason: string }) =>
      discard.mutate({ id, options }),
    busy: apply.isPending || discard.isPending,
    error: (apply.error ?? discard.error)?.message ?? null,
  };
}
