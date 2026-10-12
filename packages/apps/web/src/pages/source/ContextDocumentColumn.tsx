import { useQueries } from '@tanstack/react-query';
import { Check, FileText, LoaderCircle, X } from 'lucide-react';
import { useId, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { documentProgress } from '../../lib/documents';
import { keys } from '../../lib/query-keys';
import { liveInterval } from '../../lib/realtime';
import { blocks, materialState, readMaterial, type ContextDraft } from '../../lib/source-context';
import { useRealtimeQueries } from '../../lib/useRealtime';

export function ContextDocumentColumn({
  projectId,
  draft,
  actions,
}: {
  projectId: string;
  draft: Pick<ContextDraft, 'materials' | 'material_refs'>;
  actions?: ReactNode;
}) {
  const { t } = useTranslation('sourceContext');
  const headingId = useId();
  const live = useRealtimeQueries(
    projectId,
    'document',
    draft.materials.map((material) => ({
      resourceId: material.document_id,
      key: keys.document(projectId, material.document_id),
    })),
  );
  const queries = useQueries({
    queries: draft.materials.map((material) => ({
      queryKey: keys.document(projectId, material.document_id),
      queryFn: () => readMaterial(projectId, material.document_id),
      refetchInterval: (query: { state: { data?: Awaited<ReturnType<typeof readMaterial>> } }) => {
        const status = query.state.data?.status;
        const working = status === 'uploaded' || status === 'processing';
        return liveInterval(live, working, working ? 2500 : false);
      },
    })),
  });
  return (
    <section className="analysis-flow-column" data-column="documents" aria-labelledby={headingId}>
      <header className="analysis-document-heading">
        <h4 id={headingId}>{t('attachTitle')}</h4>
        {actions}
        <span className="analysis-flow-count">{draft.materials.length}</span>
      </header>
      <ul aria-labelledby={headingId}>
        {draft.materials.map((material, index) => {
          const query = queries[index];
          const doc = query.data;
          const ref = draft.material_refs.find((ref) => ref.document_id === material.document_id);
          const name = doc?.name || ref?.name || t('loading');
          const state = materialState(doc);
          const failed = query.isError || blocks(state);
          const reading = query.isPending || state === 'analyzing';
          const status = query.isError
            ? query.error.message
            : query.isPending
              ? t('loading')
              : doc && (state === 'analyzing' || doc.quality?.state === 'partial')
                ? documentProgress(doc)
                : t(`doc.${state}`);
          return (
            <li key={material.document_id} data-failed={failed || undefined} title={name}>
              <FileText className="analysis-flow-table-icon" size={14} aria-hidden="true" />
              <span className="analysis-document-name">
                <span>{name}</span>
                <small>{status}</small>
              </span>
              {failed ? (
                <X size={13} aria-hidden="true" />
              ) : reading ? (
                <LoaderCircle className="analysis-file-spinner" size={14} aria-hidden="true" />
              ) : state === 'analyzed' ? (
                <Check className="analysis-flow-check" size={13} aria-hidden="true" />
              ) : null}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
