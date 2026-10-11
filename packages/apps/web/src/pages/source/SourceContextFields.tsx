import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { FileText, Paperclip, X } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { documentsApi, type DocumentTicket } from '../../lib/documents';
import { keys } from '../../lib/query-keys';
import {
  contextApi,
  contextWorking,
  useContextCapabilities,
  type ContextMaterial,
} from '../../lib/source-context';
import './source-context.css';

export type AttachmentState = { draftId?: string; hasFiles: boolean; ready: boolean };
export const NO_ATTACHMENT: AttachmentState = { hasFiles: false, ready: true };
type Item = { id: string; file: File; purpose: ContextMaterial['purpose']; progress: number };
type Props = { projectId: string; sourceId?: string; onChange: (value: AttachmentState) => void };

/** Reserve the document's purpose before completing its upload, so no analysis races it. */
export function SourceContextFields(props: Props) {
  return <AttachmentFields key={`${props.projectId}:${props.sourceId ?? ''}`} {...props} />;
}

function AttachmentFields({ projectId, sourceId, onChange }: Props) {
  const { t } = useTranslation('sourceContext');
  const cache = useQueryClient();
  const capability = useContextCapabilities(projectId);
  const [items, setItems] = useState<Item[]>([]);
  const [draftId, setDraftId] = useState<string>();
  // Folded to one line until opened or attached: the connect dialog stays compact.
  const [expanded, setExpanded] = useState(false);
  const started = useRef<
    { requestId: string; tickets: DocumentTicket[]; sent: Set<string> } | undefined
  >(undefined);
  const prepared = useQuery({
    queryKey: keys.contextDraft(projectId, draftId ?? ''),
    queryFn: () => contextApi.get(projectId, draftId!),
    enabled: !!draftId,
    refetchInterval: (query) => (contextWorking(query.state.data) ? 2000 : false),
    refetchOnWindowFocus: false,
  });
  const saved = useQuery({
    queryKey: keys.sourceContextDrafts(projectId),
    queryFn: () => contextApi.list(projectId),
    enabled: capability.data?.enabled === true && !sourceId,
  });
  const prepare = useMutation({
    mutationFn: async () => {
      if (!started.current) {
        const tickets = await documentsApi.tickets(
          projectId,
          items.map((item) => item.file),
        );
        started.current = { requestId: crypto.randomUUID(), tickets, sent: new Set() };
      }
      const work = started.current;
      const view = await contextApi.create(
        projectId,
        work.requestId,
        work.tickets.map((ticket, index) => ({
          document_id: ticket.document.id,
          purpose: items[index].purpose,
        })),
        sourceId,
      );
      setDraftId(view.draft.id);
      cache.setQueryData(keys.contextDraft(projectId, view.draft.id), view);
      // Bound concurrency also keeps several large guides from filling the uplink at once.
      for (let offset = 0; offset < items.length; offset += 2) {
        await Promise.all(
          items.slice(offset, offset + 2).map(async (item, at) => {
            const ticket = work.tickets[offset + at];
            if (!work.sent.has(item.id)) {
              await documentsApi.send(ticket, item.file, (progress) =>
                setItems((current) =>
                  current.map((value) => (value.id === item.id ? { ...value, progress } : value)),
                ),
              );
              work.sent.add(item.id);
            }
            // A lost completion response is read back; a running document is not submitted twice.
            const document = await documentsApi.get(projectId, ticket.document.id);
            if (document.status === 'uploaded') await documentsApi.complete(projectId, document.id);
          }),
        );
      }
      await cache.invalidateQueries({ queryKey: keys.contextDraft(projectId, view.draft.id) });
      await cache.invalidateQueries({ queryKey: keys.sourceContextDrafts(projectId) });
      await cache.invalidateQueries({ queryKey: keys.documents(projectId) });
    },
  });
  const remove = useMutation({
    mutationFn: async () => {
      if (draftId) {
        const current = await contextApi.get(projectId, draftId);
        await contextApi.cancel(projectId, draftId, current.draft.version);
      }
    },
    onSuccess: () => {
      setDraftId(undefined);
      setItems([]);
      started.current = undefined;
      prepare.reset();
      void cache.invalidateQueries({ queryKey: keys.sourceContextDrafts(projectId) });
    },
  });
  const retry = useMutation({
    mutationFn: async () => {
      if (!draftId) return;
      const current = await contextApi.get(projectId, draftId);
      for (const material of current.draft.materials) {
        const document = await documentsApi.get(projectId, material.document_id);
        if (document.status === 'failed') await documentsApi.reanalyze(projectId, document.id);
      }
      const refreshed = await contextApi.retry(projectId, draftId, current.draft.version);
      cache.setQueryData(keys.contextDraft(projectId, draftId), refreshed);
      await cache.invalidateQueries({ queryKey: keys.contextDraft(projectId, draftId) });
    },
  });
  const phase = prepared.data?.draft.phase;
  const hasFiles = items.length > 0 || !!draftId;
  const ready = !hasFiles || (!prepare.isPending && (phase === 'ready' || phase === 'review'));
  useEffect(() => {
    onChange({ draftId, hasFiles, ready });
  }, [draftId, hasFiles, ready, onChange]);

  if (!capability.data?.enabled) return null;
  const working = prepare.isPending || contextWorking(prepared.data);
  return (
    <details
      className="source-context-attach"
      aria-label={t('attachTitle')}
      open={expanded || hasFiles}
      onToggle={(event) => setExpanded(event.currentTarget.open)}
    >
      <summary>
        <Paperclip size={14} aria-hidden="true" />
        {t('attachTitle')} · {t('optional')}
      </summary>
      <p className="field-hint">{t('attachHint')}</p>
      {!hasFiles && !!saved.data?.drafts.length && (
        <label className="field">
          {t('reuse')}
          <select value="" onChange={(event) => setDraftId(event.target.value || undefined)}>
            <option value="">{t('choosePrepared')}</option>
            {saved.data.drafts.map((draft) => (
              <option key={draft.id} value={draft.id}>
                {draft.material_refs?.map((material) => material.name).join(', ') ||
                  t('preparingFiles')}
                {' · '}
                {t(`phase.${draft.phase}`)}
              </option>
            ))}
          </select>
        </label>
      )}
      {!draftId && (
        <>
          <label className="context-file-picker">
            <Paperclip size={15} aria-hidden="true" />
            {t('chooseFiles')}
            <input
              type="file"
              multiple
              accept=".xlsx,.docx,.pdf,.md,.txt"
              className="visually-hidden"
              disabled={prepare.isPending}
              onChange={(event) => {
                const added = Array.from(event.target.files ?? []).map((file): Item => ({
                  id: crypto.randomUUID(),
                  file,
                  progress: 0,
                  purpose: file.name.toLowerCase().endsWith('.xlsx') ? 'schema' : 'guide',
                }));
                setItems((current) => [...current, ...added]);
                started.current = undefined;
                prepare.reset();
                event.target.value = '';
              }}
            />
          </label>
          <ul className="context-attachments">
            {items.map((item) => (
              <li key={item.id}>
                <FileText size={15} aria-hidden="true" />
                <span className="context-file-name" title={item.file.name}>
                  {item.file.name}
                </span>
                <select
                  aria-label={t('purposeOf', { name: item.file.name })}
                  value={item.purpose}
                  disabled={prepare.isPending}
                  onChange={(event) =>
                    setItems((current) =>
                      current.map((value) =>
                        value.id === item.id
                          ? { ...value, purpose: event.target.value as Item['purpose'] }
                          : value,
                      ),
                    )
                  }
                >
                  {item.file.name.toLowerCase().endsWith('.xlsx') && (
                    <option value="schema">{t('purpose.schema')}</option>
                  )}
                  <option value="glossary">{t('purpose.glossary')}</option>
                  <option value="guide">{t('purpose.guide')}</option>
                </select>
                <button
                  type="button"
                  className="context-icon-button"
                  aria-label={t('removeFile', { name: item.file.name })}
                  disabled={prepare.isPending}
                  onClick={() => {
                    setItems((current) => current.filter((value) => value.id !== item.id));
                    started.current = undefined;
                  }}
                >
                  <X size={15} aria-hidden="true" />
                </button>
              </li>
            ))}
          </ul>
          {!!items.length && (
            <Button
              variant="secondary"
              onClick={() => prepare.mutate()}
              disabled={prepare.isPending || items.length > 16}
            >
              {prepare.isPending ? t('uploading') : t('prepare')}
            </Button>
          )}
          {items.length > 16 && (
            <p className="form-error" role="alert">
              {t('tooMany')}
            </p>
          )}
        </>
      )}
      {draftId && (
        <div className="context-prepared">
          <p role="status">
            {working ? t('preparingFiles') : phase ? t(`phase.${phase}`) : t('loading')}
            {ready && (
              <span className="field-hint">
                {sourceId ? t('readyToReview') : t('readyToConnect')}
              </span>
            )}
          </p>
          {prepared.data?.draft.material_refs?.map((material) => (
            <span className="context-material" key={material.document_id}>
              <FileText size={14} aria-hidden="true" />
              {material.name}
              <small>{t(`purpose.${material.purpose}`)}</small>
            </span>
          ))}
          {prepare.isPending && items.some((item) => item.progress < 1) && (
            <progress
              max={items.length}
              value={items.reduce((sum, item) => sum + item.progress, 0)}
              aria-label={t('uploading')}
            />
          )}
          <Button
            variant="ghost"
            onClick={() => remove.mutate()}
            disabled={remove.isPending || prepare.isPending}
          >
            {t('removeAttachment')}
          </Button>
        </div>
      )}
      {[prepare.error, prepared.error, remove.error, retry.error]
        .filter(Boolean)
        .map((error, index) => (
          <p key={index} role="alert" className="form-error">
            {error!.message}
          </p>
        ))}
      {prepared.data?.draft.error && (
        <p role="alert" className="form-error">
          {prepared.data.draft.error}
        </p>
      )}
      {phase === 'failed' && (
        <Button variant="secondary" onClick={() => retry.mutate()} disabled={retry.isPending}>
          {t('retry')}
        </Button>
      )}
      {draftId && prepare.isError && (
        <Button variant="secondary" onClick={() => prepare.mutate()} disabled={prepare.isPending}>
          {t('retryUpload')}
        </Button>
      )}
    </details>
  );
}
