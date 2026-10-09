import { useTranslation } from 'react-i18next';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import { ApiError } from '../../lib/api';
import {
  knowledgeApi,
  reviewReading,
  type Impact,
  type KnowledgeSnapshot,
} from '../../lib/knowledge';
import { keys } from '../../lib/query-keys';
import { useDraft } from './DraftContext';

/**
 * Sending the draft: applied (an editor) or proposed (a viewer), as a change set with a
 * title, checked on the knowledge version shown now with the impact read in the review.
 * The draft records the version it was begun on with its first change.
 */
export function useDraftSend(
  projectId: string,
  snapshot: KnowledgeSnapshot,
  { onSent }: { onSent: () => void },
) {
  const draft = useDraft();
  const queryClient = useQueryClient();
  const { t } = useTranslation('review');
  const [title, setTitle] = useState('');
  // The impact read in the review: its token goes with the apply.
  const [read, setRead] = useState<Impact | null>(null);
  const begun = Boolean(draft?.changes.length);
  useEffect(() => {
    if (begun) draft?.begin(snapshot.version);
  }, [begun, draft, snapshot.version]);
  const send = useMutation({
    mutationFn: () => {
      if (draft!.canApply && !read) throw new Error(t('needImpact'));
      return knowledgeApi.propose(projectId, {
        title,
        changes: draft!.changes,
        apply: draft!.canApply,
        // Checked on the version shown now (the review read its impact on it), so the
        // server refuses it if the knowledge moves on before it lands.
        ...(draft!.canApply && read ? reviewReading(read) : {}),
        base_version: snapshot.version,
      });
    },
    onSuccess: () => {
      draft!.clear();
      onSent();
      setTitle('');
      void queryClient.invalidateQueries({ queryKey: keys.knowledge.all(projectId) });
    },
    // Refused because the knowledge moved on: read it again, so the review is of what is
    // in force now.
    onError: (error) => {
      if (error instanceof ApiError && error.status === 409) {
        void queryClient.invalidateQueries({ queryKey: keys.knowledge.all(projectId) });
      }
    },
  });
  return { draft, title, setTitle, setRead, send };
}
