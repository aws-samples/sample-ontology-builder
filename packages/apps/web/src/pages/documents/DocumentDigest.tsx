import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { request } from '../../lib/api';

type Digest = {
  definitions: number;
  rules: number;
  other_names: number;
  lists: number;
  formulas: number;
  now: number;
  in_flow: number;
  quiet: number;
};

/** What the document's analysis made of the project's knowledge, in one sentence, and how
 * much of it a person needs to look at. Hidden where the reader may not see the review. */
export function DocumentDigest({
  projectId,
  documentId,
}: {
  projectId: string;
  documentId: string;
}) {
  const { t } = useTranslation('documents');
  const digest = useQuery({
    queryKey: ['document-digest', projectId, documentId],
    queryFn: ({ signal }) =>
      request<Digest>(
        `/projects/${encodeURIComponent(projectId)}/knowledge/decisions/digest?document=${encodeURIComponent(documentId)}`,
        { signal },
      ),
    retry: false,
    staleTime: 30_000,
  });
  const d = digest.data;
  if (!d) return null;
  const made = [
    t('digest.definitions', { count: d.definitions }),
    d.other_names ? t('digest.otherNames', { count: d.other_names }) : '',
    d.formulas ? t('digest.formulas', { count: d.formulas }) : '',
    d.rules ? t('digest.rules', { count: d.rules }) : '',
  ].filter(Boolean);
  return (
    <p className="document-digest" role="status">
      {t('digest.made', { list: made.join(t('digest.separator')) })}{' '}
      {d.now ? t('digest.toReview', { count: d.now }) : t('digest.nothingToReview')}
      {d.in_flow ? ` ${t('digest.inFlow', { count: d.in_flow })}` : ''}
    </p>
  );
}
