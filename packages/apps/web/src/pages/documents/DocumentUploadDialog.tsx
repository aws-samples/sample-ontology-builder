import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, RotateCcw, Upload } from 'lucide-react';
import { useRef, useState, type DragEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import {
  documentProgress,
  documentsApi,
  type DocumentRecord,
  type DocumentTicket,
} from '../../lib/documents';
import { keys } from '../../lib/query-keys';
import { liveInterval } from '../../lib/realtime';
import { useRealtimeQuery } from '../../lib/useRealtime';

const ACCEPT = [
  '.pdf',
  '.docx',
  '.doc',
  '.pptx',
  '.ppt',
  '.xlsx',
  '.xls',
  '.md',
  '.txt',
  '.html',
  '.htm',
  '.png',
  '.jpg',
  '.jpeg',
  '.mp3',
  '.wav',
  '.m4a',
  '.mp4',
  '.mov',
].join(',');

type UploadItem = {
  id: string;
  name: string;
  file?: File;
  progress: number;
  phase: 'queued' | 'uploading' | 'starting' | 'submitted' | 'failed';
  ticket?: DocumentTicket;
  sent?: boolean;
  document?: DocumentRecord;
  error?: string;
};

function SubmittedStatus({ projectId, document }: { projectId: string; document: DocumentRecord }) {
  const key = keys.document(projectId, document.id);
  const live = useRealtimeQuery(projectId, 'document', key, document.id);
  const query = useQuery({
    queryKey: key,
    queryFn: () => documentsApi.get(projectId, document.id),
    initialData: document,
    refetchInterval: (q) => {
      const running = ['uploaded', 'processing'].includes(q.state.data?.status ?? '');
      return liveInterval(live, running, running ? 3000 : false);
    },
  });
  return <small>{documentProgress(query.data)}</small>;
}

/** Keep each upload's identity and completed phase when another file fails. */
export function DocumentUploadDialog({
  projectId,
  open,
  onClose,
}: {
  projectId: string;
  open: boolean;
  onClose: () => void;
}) {
  const { t } = useTranslation('documents');
  const client = useQueryClient();
  const [items, setItems] = useState<UploadItem[]>([]);
  const current = useRef<UploadItem[]>([]);
  const active = useRef(false);
  const [busy, setBusy] = useState(false);
  const [dragging, setDragging] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const update = (id: string, patch: Partial<UploadItem>) => {
    current.current = current.current.map((item) =>
      item.id === id ? { ...item, ...patch } : item,
    );
    setItems(current.current);
  };
  async function run(ids: string[]) {
    if (active.current) return;
    active.current = true;
    setBusy(true);
    const queue = [...ids];
    async function worker() {
      for (let id = queue.shift(); id; id = queue.shift()) {
        const item = current.current.find((row) => row.id === id)!;
        if (!item.file) continue;
        try {
          update(id, { phase: item.sent ? 'starting' : 'uploading', error: undefined });
          const ticket = item.ticket ?? (await documentsApi.tickets(projectId, [item.file]))[0];
          update(id, { ticket });
          if (!item.sent) {
            await documentsApi.send(ticket, item.file, (progress) => update(id!, { progress }));
            update(id, { sent: true, progress: 1 });
          }
          update(id, { phase: 'starting' });
          const document = await documentsApi.complete(projectId, ticket.document.id);
          update(id, { phase: 'submitted', document, file: undefined });
        } catch (error) {
          update(id, {
            phase: 'failed',
            error: error instanceof Error ? error.message : t('upload.failed'),
          });
        } finally {
          void client.invalidateQueries({ queryKey: keys.documents(projectId) });
        }
      }
    }
    try {
      await Promise.allSettled(Array.from({ length: Math.min(3, queue.length) }, worker));
    } finally {
      active.current = false;
      setBusy(false);
    }
  }
  const send = (files: FileList | null) => {
    if (!files?.length || active.current) return;
    const added: UploadItem[] = [...files].map((file) => ({
      id: crypto.randomUUID(),
      name: file.name,
      file,
      progress: 0,
      phase: 'queued',
    }));
    current.current = [...current.current, ...added];
    setItems(current.current);
    void run(added.map((item) => item.id));
  };
  const failed = items.filter((item) => item.phase === 'failed');
  return (
    <Dialog open={open} title={t('upload.title')} onClose={onClose}>
      <div className="document-upload">
        <div
          className="document-drop"
          data-dragging={dragging && !busy}
          onDragOver={(event: DragEvent) => {
            event.preventDefault();
            if (!busy) setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={(event: DragEvent) => {
            event.preventDefault();
            setDragging(false);
            send(event.dataTransfer.files);
          }}
        >
          <Upload size={20} aria-hidden="true" />
          <span>
            <strong>{t('list.dropTitle')}</strong>
            <small>{t('list.dropFormats')}</small>
          </span>
          <Button variant="secondary" disabled={busy} onClick={() => input.current?.click()}>
            {t('list.chooseFiles')}
          </Button>
          <input
            ref={input}
            type="file"
            multiple
            accept={ACCEPT}
            hidden
            aria-label={t('list.filesToUpload')}
            onChange={(event) => {
              send(event.target.files);
              event.target.value = '';
            }}
          />
        </div>
        {!!items.length && (
          <ul className="document-uploads" aria-label={t('list.uploading')}>
            {items.map((item) => (
              <li key={item.id} className="document-upload-item" data-state={item.phase}>
                <div className="document-upload-copy">
                  <strong>{item.name}</strong>
                  {item.phase === 'submitted' && item.document ? (
                    <SubmittedStatus projectId={projectId} document={item.document} />
                  ) : (
                    <small>{t(`upload.phase.${item.phase}`)}</small>
                  )}
                  {item.error && (
                    <small className="form-error" role="alert">
                      {item.error}
                    </small>
                  )}
                </div>
                {item.phase === 'uploading' && (
                  <progress
                    max={1}
                    value={item.progress}
                    aria-label={t('upload.fileProgress', { name: item.name })}
                  />
                )}
                {item.phase === 'submitted' && (
                  <Check size={16} aria-label={t('upload.received')} />
                )}
                {item.phase === 'failed' && (
                  <Button variant="secondary" disabled={busy} onClick={() => void run([item.id])}>
                    <RotateCcw size={14} aria-hidden="true" />
                    {t('upload.retryFile')}
                  </Button>
                )}
              </li>
            ))}
          </ul>
        )}
        <p className="field-hint">{t('upload.hint')}</p>
        <div className="edit-actions">
          {!!failed.length && (
            <Button
              variant="secondary"
              disabled={busy}
              onClick={() => void run(failed.map((item) => item.id))}
            >
              {t('upload.retryFailed', { count: failed.length })}
            </Button>
          )}
          <Button variant="secondary" onClick={onClose}>
            {t('upload.close')}
          </Button>
        </div>
      </div>
    </Dialog>
  );
}
