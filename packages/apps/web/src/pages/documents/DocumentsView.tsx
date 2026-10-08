import { useQuery } from '@tanstack/react-query';
import {
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  FileAudio,
  FileImage,
  FileText,
  FileVideo,
  Plus,
  Presentation,
  Search,
} from 'lucide-react';
import { useEffect, useState } from 'react';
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
import { DocumentUploadDialog } from './DocumentUploadDialog';
import './documents.css';
import { jobError } from '../../lib/jobs';
import { keys } from '../../lib/query-keys';

// Documents per page: names, newest first; earlier attempts fold under each.
export const PAGE_SIZE = 20;

const uploadedAt = () =>
  new Intl.DateTimeFormat(locale(), {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });

export function useDocuments(projectId: string, enabled = true) {
  return useQuery({
    queryKey: keys.documents(projectId),
    enabled,
    queryFn: async () => {
      const { documents } = await documentsApi.list(projectId);
      return { documents: documents.map(asRead) };
    },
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
          <small className="document-error">
            {jobError(doc.error).split('\n')[0].slice(0, 90)}
          </small>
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
  const [opened, setOpened] = useState<string | null>(initial);
  useEffect(() => onOpenedChange?.(opened !== null), [opened, onOpenedChange]);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [adding, setAdding] = useState(false);
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(0);
  const words = search.trim().toLocaleLowerCase(locale());
  const all = documents.data ? byName(documents.data) : [];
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
