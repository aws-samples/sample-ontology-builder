import { useMutation, useQueries, useQueryClient } from '@tanstack/react-query';
import { AlertTriangle, CheckCircle2, FileText } from 'lucide-react';
import { useRef, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { asRead, documentProgress, type DocumentRecord } from '../../lib/documents';
import { keys } from '../../lib/query-keys';
import { liveInterval } from '../../lib/realtime';
import { useRealtimeQueries } from '../../lib/useRealtime';
import {
  blocks,
  materialState,
  prepareWithout,
  PREPARING,
  readMaterial,
  retryPreparation,
  type ContextReview,
  type MaterialState,
} from '../../lib/source-context';

/** A file still on its way up, by the document it was given. */
export type Upload = { documentId: string; name: string; progress: number };

type Props = {
  projectId: string;
  view: ContextReview;
  uploads?: Upload[];
  writable?: boolean;
  /** Said under the heading once the documents are ready. */
  readyHint?: string;
  /** Beside the heading: what takes the attachment back, where there is one. */
  actions?: ReactNode;
  /** The draft that replaced this one, prepared without the documents that failed. */
  onReplace?: (draftId: string) => void;
};

/** Each attached document and where it is, and when one stops the preparation, which one,
 * why, and the two ways on: analyse it again, or leave it out and go on with the rest. */
export function ContextPreparation({
  projectId,
  view,
  uploads = [],
  writable = true,
  readyHint,
  actions,
  onReplace,
}: Props) {
  const { t } = useTranslation('sourceContext');
  const cache = useQueryClient();
  const { draft } = view;
  const preparing = (PREPARING as readonly string[]).includes(draft.phase);
  const failed = draft.phase === 'failed' && !draft.confirmed_revision;
  // Each document is read again when its own record changes.
  const live = useRealtimeQueries(
    projectId,
    'document',
    draft.materials.map((material) => ({
      resourceId: material.document_id,
      key: keys.document(projectId, material.document_id),
    })),
  );
  const docs = useQueries({
    queries: draft.materials.map((material) => ({
      queryKey: keys.document(projectId, material.document_id),
      queryFn: async () => {
        const read = await readMaterial(projectId, material.document_id);
        return read && asRead(read);
      },
      refetchInterval: (query: { state: { data?: DocumentRecord | null } }) => {
        const working = preparing || query.state.data?.status === 'processing';
        return liveInterval(live, working, working ? 2500 : false);
      },
      refetchOnWindowFocus: false,
    })),
  });
  const rows = draft.materials.map((material, index) => {
    const doc = docs[index]?.data;
    const upload = uploads.find((item) => item.documentId === material.document_id);
    const ref = draft.material_refs.find((item) => item.document_id === material.document_id);
    const state = materialState(doc);
    return {
      id: material.document_id,
      purpose: material.purpose,
      name: doc?.name ?? ref?.name ?? upload?.name ?? t('loading'),
      doc,
      // An upload under way is said as such; the document itself still says "uploaded".
      uploading: state === 'waiting' && !!upload && upload.progress < 1 ? upload.progress : null,
      state,
    };
  });
  const blocked = rows.filter((row) => blocks(row.state));
  // Left out, the others go on as a new draft: only where that draft can be shown.
  const rest = onReplace ? rows.length - blocked.length : 0;
  const analyzed = rows.filter((row) => row.state === 'analyzed').length;

  function refresh(next: ContextReview) {
    cache.setQueryData(keys.contextDraft(projectId, next.draft.id), next);
    void cache.invalidateQueries({ queryKey: keys.contextDraft(projectId, next.draft.id) });
    void cache.invalidateQueries({ queryKey: keys.sourceContextDrafts(projectId) });
    for (const row of rows)
      void cache.invalidateQueries({ queryKey: keys.document(projectId, row.id) });
  }
  const retry = useMutation({
    mutationFn: () => retryPreparation(projectId, draft.id),
    onSuccess: refresh,
  });
  // One intent per set left out: a lost response, clicked again, gets the same draft back.
  const intents = useRef(new Map<string, string>());
  const without = useMutation({
    mutationFn: () => {
      const ids = new Set(blocked.map((row) => row.id));
      const key = [...ids].sort().join('\n');
      let requestId = intents.current.get(key);
      if (!requestId) {
        requestId = crypto.randomUUID();
        intents.current.set(key, requestId);
      }
      return prepareWithout(projectId, draft.id, requestId, ids);
    },
    onSuccess: (next) => {
      refresh(next);
      onReplace?.(next.draft.id);
    },
  });
  const pending = retry.isPending || without.isPending;
  // Which document stopped it is known once each is read; until then nothing is blamed.
  const read = docs.every((query) => !query.isPending);
  const retryable = blocked.some((row) => row.state !== 'missing') || !blocked.length;

  let heading: ReactNode;
  if (failed) heading = t('failedTitle');
  else if (preparing || uploads.some((item) => item.progress < 1))
    heading = (
      <>
        <span className="context-prep-dot" aria-hidden="true" />
        {t('phase.preparing')}
        <small>{t('analyzedCount', { done: analyzed, count: rows.length })}</small>
      </>
    );
  else
    heading = (
      <>
        <CheckCircle2 size={15} aria-hidden="true" className="context-prep-done" />
        {t(`phase.${draft.phase}`)}
        {readyHint && <small>{readyHint}</small>}
      </>
    );

  return (
    <section className="context-prep" data-phase={draft.phase} aria-label={t('attachTitle')}>
      <header className="context-prep-head">
        <p role="status">{heading}</p>
        {actions}
      </header>
      <ul className="context-prep-docs">
        {rows.map((row) => (
          <li key={row.id} data-state={row.uploading !== null ? 'uploading' : row.state}>
            <FileText size={15} aria-hidden="true" />
            <span className="context-prep-name">
              <strong title={row.name}>{row.name}</strong>
              <small>
                {t(`purpose.${row.purpose}`)}
                {/* Which step of its analysis, beside what it is for: "내용 읽기 3/10". */}
                {row.uploading === null && row.state === 'analyzing' && row.doc && (
                  <> · {documentProgress(row.doc)}</>
                )}
              </small>
            </span>
            <span className="context-prep-chip">
              {row.uploading !== null
                ? t('doc.uploading', { percent: Math.round(row.uploading * 100) })
                : t(`doc.${row.state}`)}
            </span>
            {row.uploading !== null && (
              <progress
                value={row.uploading}
                max={1}
                aria-label={t('doc.uploading', { percent: Math.round(row.uploading * 100) })}
              />
            )}
            {row.uploading === null && row.state === 'analyzing' && row.doc && (
              // The pieces read, while reading; until then a bar that only moves.
              <progress
                aria-label={documentProgress(row.doc)}
                {...(row.doc.stage === 'extract' && row.doc.segments
                  ? { value: row.doc.extracted, max: row.doc.segments }
                  : {})}
              />
            )}
            {blocks(row.state) && (
              <p className="context-prep-reason">{reason(row.state, row.doc)}</p>
            )}
          </li>
        ))}
      </ul>
      {preparing && !uploads.some((item) => item.progress < 1) && (
        <p className="field-hint">{t('keepsGoing')}</p>
      )}
      {failed && read && (
        <div className="context-prep-failure" role="alert">
          <AlertTriangle size={16} aria-hidden="true" />
          <div>
            <p>{failureText()}</p>
            {writable && (
              <div className="context-prep-actions">
                {retryable && (
                  <Button variant="secondary" disabled={pending} onClick={() => retry.mutate()}>
                    {t('retry')}
                  </Button>
                )}
                {!!blocked.length && rest > 0 && (
                  <Button variant="ghost" disabled={pending} onClick={() => without.mutate()}>
                    {blocked.length === 1
                      ? t('continueWithoutOne')
                      : t('continueWithoutMany', { count: blocked.length })}
                  </Button>
                )}
              </div>
            )}
          </div>
        </div>
      )}
      {[retry.error, without.error].filter(Boolean).map((error, index) => (
        <p key={index} role="alert" className="form-error">
          {error!.message}
        </p>
      ))}
    </section>
  );

  function reason(state: MaterialState, doc: DocumentRecord | null | undefined) {
    if (state === 'partial') return t('reason.partial');
    if (state === 'missing') return t('reason.missing');
    return doc?.error || t('reason.failed');
  }

  function failureText() {
    // Nothing of the documents says why: the draft's own words are all there is.
    if (!blocked.length) return draft.error || t('reason.prepare');
    const count = blocked.length;
    if (count === 1)
      return rest
        ? t('fixOrSkipOne', { name: blocked[0].name, rest })
        : t('fixAllOne', { name: blocked[0].name });
    return rest ? t('fixOrSkipMany', { count, rest }) : t('fixAllMany', { count });
  }
}
