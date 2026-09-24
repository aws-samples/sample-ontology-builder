import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ChevronDown,
  FileAudio,
  FileImage,
  FileText,
  FileVideo,
  Presentation,
  Upload,
} from 'lucide-react';
import { useEffect, useRef, useState, type DragEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { locale } from '../../i18n';
import { refetchWhile } from '../../lib/activity';
import {
  documentKind,
  documentProgress,
  documentsApi,
  type DocumentRecord,
} from '../../lib/documents';
import { usePendingChanges } from '../source/KnowledgeEditor';
import { DocumentDetail } from './DocumentDetail';
import './documents.css';

const ACCEPT = [
  '.pdf',
  '.docx',
  '.pptx',
  '.xlsx',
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

const uploadedAt = () =>
  new Intl.DateTimeFormat(locale(), {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });

export function useDocuments(projectId: string, enabled = true) {
  return useQuery({
    queryKey: ['documents', projectId],
    enabled,
    queryFn: () => documentsApi.list(projectId),
    select: (data) => data.documents,
    refetchInterval: (query) =>
      refetchWhile(
        Boolean(
          query.state.data?.documents.some(
            (d) => d.status === 'processing' || d.status === 'uploaded',
          ),
        ),
      ),
  });
}

function KindIcon({ doc }: { doc: DocumentRecord }) {
  const type = doc.media_type;
  const Icon = type.startsWith('image/')
    ? FileImage
    : type.startsWith('audio/')
      ? FileAudio
      : type.startsWith('video/')
        ? FileVideo
        : type.includes('presentation')
          ? Presentation
          : FileText;
  return <Icon size={20} aria-hidden="true" />;
}

function size(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(1)}MB`;
  if (bytes >= 1024) return `${Math.round(bytes / 1024)}KB`;
  return `${bytes}B`;
}

/** Documents of the same name, newest first: the one to read, and earlier attempts. */
export function byName(
  documents: DocumentRecord[],
): { current: DocumentRecord; earlier: DocumentRecord[] }[] {
  const groups = new Map<string, DocumentRecord[]>();
  for (const doc of [...documents].sort((a, b) => b.uploaded_at.localeCompare(a.uploaded_at))) {
    groups.set(doc.name, [...(groups.get(doc.name) ?? []), doc]);
  }
  return [...groups.values()].map((docs) => {
    // The newest analysed one is what the document says; a newer failure is shown beside it.
    const current = docs.find((d) => d.status !== 'failed') ?? docs[0];
    return { current, earlier: docs.filter((d) => d !== current) };
  });
}

/** The document to read for each name. */
export function currentDocuments(documents: DocumentRecord[]): DocumentRecord[] {
  return byName(documents).map((g) => g.current);
}

function DocumentRow({
  doc,
  onOpen,
  earlier,
  proposals = 0,
  current = false,
}: {
  doc: DocumentRecord;
  onOpen: (id: string) => void;
  earlier?: number;
  /** Changes it proposed that still wait for a person. */
  proposals?: number;
  /** Open beside the list. */
  current?: boolean;
}) {
  const { t } = useTranslation('documents');
  return (
    <button
      type="button"
      className="document-row"
      aria-current={current || undefined}
      onClick={() => onOpen(doc.id)}
    >
      <KindIcon doc={doc} />
      <span className="document-row-name">
        <strong>{doc.name}</strong>
        <small>
          {documentKind(doc)} · {size(doc.size)} · {uploadedAt().format(new Date(doc.uploaded_at))}
          {earlier ? ` · ${t('list.earlier', { count: earlier })}` : ''}
        </small>
        {proposals > 0 && (
          <small className="document-proposals">{t('list.proposals', { count: proposals })}</small>
        )}
        {doc.status === 'failed' && doc.error && (
          <small className="document-error">{doc.error.split('\n')[0].slice(0, 90)}</small>
        )}
      </span>
      <span className="document-status" data-status={doc.status}>
        {(doc.status === 'processing' || doc.status === 'uploaded') && (
          <span className="activity-dot" aria-hidden="true" />
        )}
        {documentProgress(doc)}
        {doc.analysis_version !== null && doc.status === 'analyzed' && (
          <small>{t('list.analysisVersion', { version: doc.analysis_version })}</small>
        )}
      </span>
    </button>
  );
}

/**
 * The project's documents: drop or choose files to have them analysed into the
 * knowledge; open one to read it beside what its analysis found.
 */
export function DocumentsView({
  projectId,
  canEdit,
  initial = null,
  onOpenedChange,
}: {
  projectId: string;
  canEdit: boolean;
  /** A document to open right away (from the knowledge graph). */
  initial?: string | null;
  /** Told when a document opens beside the list, or closes. */
  onOpenedChange?: (open: boolean) => void;
}) {
  const { t } = useTranslation('documents');
  const documents = useDocuments(projectId);
  const pending = usePendingChanges(projectId);
  // What each document proposed that no one has decided yet, counted by change.
  const proposals = (id: string) =>
    (pending.data ?? [])
      .filter((c) => c.origin === `document:${id}`)
      .reduce((n, c) => n + c.changes.length, 0);
  const queryClient = useQueryClient();
  const [opened, setOpened] = useState<string | null>(initial);
  useEffect(() => onOpenedChange?.(opened !== null), [opened, onOpenedChange]);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [progress, setProgress] = useState<Record<string, number>>({});
  const [dragging, setDragging] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const upload = useMutation({
    mutationFn: (files: File[]) =>
      documentsApi.upload(projectId, files, (name, fraction) =>
        setProgress((current) => ({ ...current, [name]: fraction })),
      ),
    onSettled: () => {
      setProgress({});
      void queryClient.invalidateQueries({ queryKey: ['documents', projectId] });
    },
  });
  const send = (files: FileList | null) => {
    if (files?.length) upload.mutate([...files]);
  };

  const groups = documents.data ? byName(documents.data) : [];
  // The list stays; a document opens beside it, as a panel of its own.
  return (
    <div className={`documents-stage${opened ? ' open' : ''}`}>
      <div className="documents-view">
        {canEdit && (
          <div
            className="document-drop"
            data-dragging={dragging}
            onDragOver={(event: DragEvent) => {
              event.preventDefault();
              setDragging(true);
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
            <Button variant="secondary" onClick={() => input.current?.click()}>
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
        )}
        {Object.keys(progress).length > 0 && (
          <ul className="document-uploads" aria-label={t('list.uploading')}>
            {Object.entries(progress).map(([name, fraction]) => (
              <li key={name}>
                <span>{name}</span>
                <span className="coverage-bar" aria-hidden="true">
                  <span style={{ width: `${Math.round(fraction * 100)}%` }} />
                </span>
                <small>{Math.round(fraction * 100)}%</small>
              </li>
            ))}
          </ul>
        )}
        {upload.isError && (
          <p className="form-error" role="alert">
            {upload.error.message}
          </p>
        )}
        {documents.isPending ? (
          <p className="page-status">{t('list.loading')}</p>
        ) : documents.isError ? (
          <p className="form-error" role="alert">
            {documents.error.message}
          </p>
        ) : groups.length === 0 ? (
          <p className="sources-empty-copy">{t('list.empty')}</p>
        ) : (
          <ul className="document-list">
            {groups.map(({ current, earlier }) => (
              <li key={current.id}>
                <DocumentRow
                  doc={current}
                  onOpen={setOpened}
                  earlier={earlier.length}
                  proposals={proposals(current.id)}
                  current={opened === current.id}
                />
                {earlier.length > 0 && (
                  <>
                    <button
                      type="button"
                      className="document-earlier-toggle"
                      aria-expanded={expanded.has(current.name)}
                      onClick={() =>
                        setExpanded((names) => {
                          const next = new Set(names);
                          if (next.has(current.name)) next.delete(current.name);
                          else next.add(current.name);
                          return next;
                        })
                      }
                    >
                      <ChevronDown size={13} aria-hidden="true" />
                      {t('list.earlier', { count: earlier.length })}
                    </button>
                    {expanded.has(current.name) && (
                      <ul className="document-earlier">
                        {earlier.map((doc) => (
                          <li key={doc.id}>
                            <DocumentRow
                              doc={doc}
                              onOpen={setOpened}
                              proposals={proposals(doc.id)}
                              current={opened === doc.id}
                            />
                          </li>
                        ))}
                      </ul>
                    )}
                  </>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
      {opened && (
        <section className="documents-detail-panel" key={opened} aria-label={t('list.panel')}>
          <DocumentDetail
            projectId={projectId}
            documentId={opened}
            canEdit={canEdit}
            closeable
            onBack={() => setOpened(null)}
          />
        </section>
      )}
    </div>
  );
}
