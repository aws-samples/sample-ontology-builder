import { useQuery } from '@tanstack/react-query';
import {
  ChevronLeft,
  ChevronRight,
  FileAudio,
  FileImage,
  FileText,
  FileVideo,
  History,
  Plus,
  Presentation,
  Search,
} from 'lucide-react';
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { HistoryPicker } from '../../components/HistoryPicker';
import { locale } from '../../i18n';
import { refetchWhile } from '../../lib/activity';
import {
  asRead,
  documentKind,
  documentProgress,
  documentsApi,
  type DocumentRecord,
} from '../../lib/documents';
import { usePendingChanges } from '../source/usePendingReview';
import { DocumentDetail } from './DocumentDetail';
import { DocumentUploadDialog } from './DocumentUploadDialog';
import './documents.css';
import { jobError } from '../../lib/jobs';
import { keys } from '../../lib/query-keys';
import { useRealtimeQuery } from '../../lib/useRealtime';
import { liveInterval } from '../../lib/realtime';

// One row per name; earlier attempts are selected inside the document detail.
export const PAGE_SIZE = 20;

const uploadedAt = () =>
  new Intl.DateTimeFormat(locale(), {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });

export function useDocuments(projectId: string, enabled = true) {
  const live = useRealtimeQuery(projectId, 'document', keys.documents(projectId), '', enabled);
  return useQuery({
    queryKey: keys.documents(projectId),
    enabled,
    queryFn: async () => {
      const { documents } = await documentsApi.list(projectId);
      return { documents: documents.map(asRead) };
    },
    select: (data) => data.documents,
    refetchInterval: (query) => {
      const running = Boolean(
        query.state.data?.documents.some(
          (d) => d.status === 'processing' || d.status === 'uploaded',
        ),
      );
      return liveInterval(live, running, refetchWhile(running));
    },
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
  proposals = 0,
  current = false,
}: {
  doc: DocumentRecord;
  onOpen: (id: string) => void;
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
        <strong title={doc.name}>{doc.name}</strong>
        <small>
          {documentKind(doc)} · {size(doc.size)} · {uploadedAt().format(new Date(doc.uploaded_at))}
        </small>
        {doc.status === 'failed' && doc.error && (
          <small className="document-error">
            {jobError(doc.error).split('\n')[0].slice(0, 90)}
          </small>
        )}
      </span>
      <span className="document-row-state">
        <span className="document-status" data-status={doc.status}>
          {(doc.status === 'processing' || doc.status === 'uploaded') && (
            <span className="activity-dot" aria-hidden="true" />
          )}
          {documentProgress(doc)}
          {doc.analysis_version !== null && doc.status === 'analyzed' && (
            <small>{t('list.analysisVersion', { version: doc.analysis_version })}</small>
          )}
        </span>
        {proposals > 0 && (
          <small className="document-proposals">{t('list.proposals', { count: proposals })}</small>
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
  const [opened, setOpened] = useState<string | null>(initial);
  useEffect(() => onOpenedChange?.(opened !== null), [opened, onOpenedChange]);
  const [adding, setAdding] = useState(false);
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(0);
  const words = search.trim().toLocaleLowerCase(locale());
  const all = documents.data ? byName(documents.data) : [];
  const openedGroup = all.find(
    ({ current, earlier }) => current.id === opened || earlier.some((doc) => doc.id === opened),
  );
  const groups = words
    ? all.filter(({ current }) => current.name.toLocaleLowerCase(locale()).includes(words))
    : all;
  const pages = Math.max(1, Math.ceil(groups.length / PAGE_SIZE));
  const at = Math.min(page, pages - 1);
  const shown = groups.slice(at * PAGE_SIZE, (at + 1) * PAGE_SIZE);
  // The list stays; a document opens beside it, as a panel of its own.
  return (
    <div className={`documents-stage${opened ? ' open' : ''}`}>
      <div className="documents-view">
        <div className="documents-toolbar">
          <label className="map-search">
            <Search size={15} aria-hidden="true" />
            <input
              type="search"
              aria-label={t('list.search')}
              placeholder={t('list.search')}
              value={search}
              onChange={(event) => {
                setSearch(event.target.value);
                setPage(0);
              }}
            />
          </label>
          <span className="documents-count">{t('list.count', { count: groups.length })}</span>
          {canEdit && (
            <Button onClick={() => setAdding(true)}>
              <Plus size={16} aria-hidden="true" />
              {t('list.add')}
            </Button>
          )}
        </div>
        {documents.isPending ? (
          <p className="page-status">{t('list.loading')}</p>
        ) : documents.isError ? (
          <p className="form-error" role="alert">
            {documents.error.message}
          </p>
        ) : all.length === 0 ? (
          <p className="sources-empty-copy">{t('list.empty')}</p>
        ) : groups.length === 0 ? (
          <p className="sources-empty-copy">{t('list.noMatch')}</p>
        ) : (
          <ul className="document-list">
            {shown.map(({ current, earlier }) => (
              <li key={current.id}>
                <DocumentRow
                  doc={current}
                  onOpen={setOpened}
                  proposals={proposals(current.id)}
                  current={opened === current.id || earlier.some((doc) => doc.id === opened)}
                />
              </li>
            ))}
          </ul>
        )}
        {pages > 1 && (
          <nav className="documents-pager" aria-label={t('list.pages')}>
            <button
              type="button"
              aria-label={t('list.previous')}
              disabled={at === 0}
              onClick={() => setPage(at - 1)}
            >
              <ChevronLeft size={16} aria-hidden="true" />
            </button>
            <span>
              {t('list.range', {
                from: at * PAGE_SIZE + 1,
                to: Math.min((at + 1) * PAGE_SIZE, groups.length),
                total: groups.length,
              })}
            </span>
            <button
              type="button"
              aria-label={t('list.next')}
              disabled={at >= pages - 1}
              onClick={() => setPage(at + 1)}
            >
              <ChevronRight size={16} aria-hidden="true" />
            </button>
          </nav>
        )}
      </div>
      <DocumentUploadDialog projectId={projectId} open={adding} onClose={() => setAdding(false)} />
      {opened && (
        <section className="documents-detail-panel" aria-label={t('list.panel')}>
          <DocumentDetail
            key={opened}
            projectId={projectId}
            documentId={opened}
            canEdit={canEdit}
            closeable
            onBack={() => setOpened(null)}
            history={
              openedGroup && openedGroup.earlier.length > 0 ? (
                <HistoryPicker
                  className="document-history"
                  icon={<History size={15} aria-hidden="true" />}
                  value={opened}
                  triggerTitle={
                    opened === openedGroup.current.id
                      ? t('list.earlier', { count: openedGroup.earlier.length })
                      : t('history.viewingEarlier')
                  }
                  labels={{
                    history: t('history.label'),
                    current: (title) => title,
                    find: t('history.search'),
                    none: t('list.noMatch'),
                    empty: t('list.noMatch'),
                    count: t('history.count', { count: openedGroup.earlier.length + 1 }),
                  }}
                  items={[openedGroup.current, ...openedGroup.earlier].map((doc) => ({
                    id: doc.id,
                    title: `${doc.id === openedGroup.current.id ? `${t('history.current')} · ` : ''}${uploadedAt().format(new Date(doc.uploaded_at))}`,
                    description: `${doc.name} · ${documentProgress(doc)}`,
                    detail: <small>{documentProgress(doc)}</small>,
                  }))}
                  onPick={setOpened}
                />
              ) : undefined
            }
          />
        </section>
      )}
    </div>
  );
}
