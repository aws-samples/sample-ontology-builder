import { useQuery } from '@tanstack/react-query';
import {
  ChevronLeft,
  ChevronRight,
  FileAudio,
  FileImage,
  FileText,
  FileVideo,
  FolderOpen,
  Globe,
  Plus,
  Presentation,
  Search,
} from 'lucide-react';
import { useLayoutEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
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
import { DocumentLoading } from './DocumentLoading';
import { AddDocumentDialog, LibraryDocumentDialog } from './DocumentLibraryDialogs';
import { useCollections, useWebSources } from './useDocumentLibrary';
import { documentLibrary, type LibraryEntry } from '../../lib/document-library';
import './documents.css';
import { jobError } from '../../lib/jobs';
import { keys } from '../../lib/query-keys';
import { useRealtimeQuery } from '../../lib/useRealtime';
import { liveInterval } from '../../lib/realtime';
import { LoadError, isAbsent } from '../../components/LoadError';

// Distinct uploads remain distinct even when their file names match.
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
  useRealtimeQuery(projectId, 'source_context', keys.documents(projectId), '', enabled);
  useRealtimeQuery(projectId, 'source', keys.documents(projectId), '', enabled);
  return useQuery({
    queryKey: keys.documents(projectId),
    enabled: enabled && live !== 'connecting',
    queryFn: async ({ signal }) => {
      const { documents } = await documentsApi.list(projectId, signal);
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

/** Each upload has its own identity; an analysis retry retains that identity. */
export function currentDocuments(documents: DocumentRecord[]): DocumentRecord[] {
  return [...documents].sort((a, b) => b.uploaded_at.localeCompare(a.uploaded_at));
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
        {doc.connection_material !== undefined && (
          <small className="document-purpose">
            {doc.connection_material
              ? t('list.connectionMaterial', {
                  name:
                    doc.connections?.map((c) => c.source_name).join(' · ') || t('list.unconnected'),
                })
              : t('list.generalDocument')}
          </small>
        )}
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
  const collections = useCollections(projectId);
  const sites = useWebSources(projectId);
  const pending = usePendingChanges(projectId);
  // What each document proposed that no one has decided yet, counted by change.
  const proposals = (id: string) =>
    (pending.data ?? [])
      .filter((c) => c.origin === `document:${id}`)
      .reduce((n, c) => n + c.changes.length, 0);
  const [opened, setOpened] = useState<string | null>(initial);
  useLayoutEffect(() => onOpenedChange?.(opened !== null), [opened, onOpenedChange]);
  const [adding, setAdding] = useState(false);
  const [openedRoot, setOpenedRoot] = useState<Exclude<LibraryEntry, { kind: 'file' }>>();
  const [rootTab, setRootTab] = useState<'documents' | 'proposals' | 'knowledge'>('documents');
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(0);
  const [purpose, setPurpose] = useState<'all' | 'general' | 'connection'>('all');
  const words = search.trim().toLocaleLowerCase(locale());
  const all = documentLibrary(
    currentDocuments(documents.data ?? []),
    collections.data?.collections ?? [],
    sites.data?.sources ?? [],
  );
  const groups = all.filter(
    (entry) =>
      (purpose === 'all' ||
        (entry.kind === 'file' ? entry.document.connection_material : false) ===
          (purpose === 'connection')) &&
      [
        entry.name,
        ...(entry.kind === 'file'
          ? (entry.document.connections ?? []).map((c) => c.source_name)
          : []),
        ...(entry.kind === 'web' ? [entry.web.start_url] : []),
      ]
        .join(' ')
        .toLocaleLowerCase(locale())
        .includes(words),
  );
  const openedRecord = documents.data?.find((doc) => doc.id === opened);
  const root =
    (openedRoot &&
      all.find((entry) => entry.kind === openedRoot.kind && entry.id === openedRoot.id)) ||
    openedRoot;
  const loading = documents.isPending || collections.isPending || sites.isPending;
  const errors = [documents, collections, sites].filter(
    (query) => query.isError && !isAbsent(query.error),
  );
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
          {!loading && !errors.length && (
            <span className="documents-count">{t('list.count', { count: groups.length })}</span>
          )}
          {canEdit && (
            <Button onClick={() => setAdding(true)}>
              <Plus size={16} aria-hidden="true" />
              {t('list.add')}
            </Button>
          )}
        </div>
        <div className="document-purpose-filters" role="group" aria-label={t('list.purpose')}>
          {(['all', 'general', 'connection'] as const).map((value) => (
            <button
              type="button"
              key={value}
              aria-pressed={purpose === value}
              onClick={() => {
                setPurpose(value);
                setPage(0);
              }}
            >
              {t(`list.filter.${value}`)}
            </button>
          ))}
        </div>
        <div className="document-library-scroll">
          {loading ? (
            <DocumentLoading label={t('list.loading')} />
          ) : errors.length ? (
            errors.map((query, index) => (
              <LoadError key={index} error={query.error} onRetry={() => void query.refetch()} />
            ))
          ) : all.length === 0 ? (
            <p className="sources-empty-copy">{t('list.empty')}</p>
          ) : groups.length === 0 ? (
            <p className="sources-empty-copy">{t('list.noMatch')}</p>
          ) : (
            <ul className="document-list">
              {shown.map((current) => (
                <li key={current.id}>
                  {current.kind === 'file' ? (
                    <DocumentRow
                      doc={current.document}
                      onOpen={setOpened}
                      proposals={proposals(current.id)}
                      current={opened === current.id}
                    />
                  ) : (
                    <button
                      type="button"
                      className="document-row"
                      onClick={() => {
                        setRootTab('documents');
                        setOpenedRoot(current);
                      }}
                    >
                      {current.kind === 'web' ? (
                        <Globe aria-hidden="true" />
                      ) : (
                        <FolderOpen aria-hidden="true" />
                      )}
                      <span className="document-row-name">
                        <strong title={current.name}>{current.name}</strong>
                        <small>
                          {t(`library.${current.kind}`)}
                          {current.collection &&
                            ` · ${t(current.kind === 'web' ? 'library.pages' : 'library.files', {
                              count:
                                current.collection.documents || current.collection.import.total,
                            })}`}
                        </small>
                      </span>
                      <span className="document-row-state">
                        <span className="document-status">
                          {current.collection
                            ? t(`collection.phase.${current.collection.import.phase}`)
                            : current.kind === 'web'
                              ? t(`web.phase.${current.web.phase}`)
                              : ''}
                        </span>
                        <ChevronRight size={16} aria-hidden="true" />
                      </span>
                    </button>
                  )}
                  {current.kind !== 'file' && current.collection?.import.phase === 'review' && (
                    <Button
                      className="library-review-entry"
                      variant="secondary"
                      onClick={() => {
                        setRootTab('knowledge');
                        setOpenedRoot(current);
                      }}
                    >
                      {t('library.review')}
                    </Button>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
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
      {adding && <AddDocumentDialog projectId={projectId} onClose={() => setAdding(false)} />}
      {root && root.kind !== 'file' && (
        <LibraryDocumentDialog
          key={root.id}
          projectId={projectId}
          entry={root}
          initialTab={rootTab}
          canEdit={canEdit}
          onClose={() => setOpenedRoot(undefined)}
        />
      )}
      {opened && (
        <section className="documents-detail-panel" aria-label={t('list.panel')}>
          <DocumentDetail
            key={opened}
            projectId={projectId}
            documentId={opened}
            canEdit={canEdit}
            closeable
            onBack={() => setOpened(null)}
            usage={openedRecord?.connection_material ? (openedRecord.connections ?? []) : undefined}
          />
        </section>
      )}
    </div>
  );
}
