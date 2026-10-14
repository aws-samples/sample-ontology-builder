import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ChevronLeft, ChevronRight, FolderOpen, Plus, Search } from 'lucide-react';
import { useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { LoadError, isAbsent } from '../../components/LoadError';
import {
  MAX_FILES,
  collectionApi,
  collectionKeys,
  pickFolder,
  proposalState,
  uploadFiles,
  type BundleProposal,
  type BundleTable,
  type CollectionImport,
  type DocumentCollection,
  type SkippedFile,
} from '../../lib/document-collections';
import { KnowledgeReviewInbox } from '../project/KnowledgeReviewInbox';
import { documentProgress } from '../../lib/documents';
import { keys } from '../../lib/query-keys';
import { liveInterval } from '../../lib/realtime';
import { useRealtimeQuery } from '../../lib/useRealtime';
import { DocumentDetail } from './DocumentDetail';
import { RejectionMemory } from '../source/RejectionMemory';
import './document-collections.css';

const working = (item?: CollectionImport) =>
  !!item && ['preparing', 'analyzing'].includes(item.phase);

export function DocumentCollections({
  projectId,
  canEdit,
}: {
  projectId: string;
  canEdit: boolean;
}) {
  const { t } = useTranslation('documents');
  const cache = useQueryClient();
  const [adding, setAdding] = useState(false);
  const showPrepared = useRef(false);
  const [target, setTarget] = useState<DocumentCollection>();
  const [opened, setOpened] = useState<{ id: string; name: string }>();
  const live = useRealtimeQuery(
    projectId,
    'document_collection',
    collectionKeys.all(projectId),
    '',
    true,
    false,
  );
  const list = useQuery({
    queryKey: collectionKeys.all(projectId),
    queryFn: () => collectionApi.list(projectId),
    refetchInterval: (q) =>
      liveInterval(
        live,
        q.state.data?.collections?.some((c) => working(c.import)) ?? false,
        q.state.data?.collections?.some((c) => working(c.import)) ? 3000 : false,
      ),
  });
  if (list.isError && isAbsent(list.error)) return null;
  return (
    <section className="document-collections" aria-label={t('collection.title')}>
      <header>
        <strong>{t('collection.title')}</strong>
        {canEdit && (
          <Button
            variant="secondary"
            onClick={() => {
              setTarget(undefined);
              showPrepared.current = true;
              setAdding(true);
            }}
          >
            <Plus size={14} />
            {t('collection.add')}
          </Button>
        )}
      </header>
      {list.isError && <LoadError error={list.error} onRetry={() => void list.refetch()} compact />}
      {!list.data?.collections?.length && <p className="field-hint">{t('collection.intro')}</p>}
      <ul>
        {list.data?.collections?.map((c) => (
          <li key={c.id}>
            <button
              type="button"
              className="collection-row"
              onClick={() =>
                setOpened({
                  id:
                    c.import.phase === 'cancelled' && c.active_import
                      ? c.active_import
                      : c.pending_import || c.active_import,
                  name: c.name,
                })
              }
            >
              <FolderOpen size={18} />
              <span>
                <strong>{c.name}</strong>
                <small>
                  {t(`collection.phase.${c.import.phase}`)} · {c.import.completed}/{c.import.total}
                </small>
              </span>
            </button>
            {canEdit &&
              !['uploaded', 'preparing', 'ready', 'analyzing'].includes(c.import.phase) && (
                <button
                  type="button"
                  className="collection-update"
                  onClick={() => {
                    setTarget(c);
                    showPrepared.current = true;
                    setAdding(true);
                  }}
                >
                  {t('collection.update')}
                </button>
              )}
          </li>
        ))}
      </ul>
      <CollectionUpload
        key={target?.id ?? 'new'}
        projectId={projectId}
        open={adding}
        target={target}
        onClose={() => {
          showPrepared.current = false;
          setAdding(false);
        }}
        onPrepared={(item, name) => {
          setAdding(false);
          if (showPrepared.current) setOpened({ id: item.id, name });
          void cache.invalidateQueries({ queryKey: collectionKeys.all(projectId) });
        }}
      />
      <Dialog
        open={!!opened}
        title={opened?.name ?? t('collection.title')}
        onClose={() => setOpened(undefined)}
        className="collection-dialog"
      >
        {opened && (
          <CollectionContents
            key={opened.id}
            projectId={projectId}
            importId={opened.id}
            onImport={(id) => setOpened({ id, name: opened.name })}
            canEdit={canEdit}
          />
        )}
      </Dialog>
    </section>
  );
}

function CollectionUpload({
  projectId,
  open,
  target,
  onClose,
  onPrepared,
}: {
  projectId: string;
  open: boolean;
  target?: DocumentCollection;
  onClose: () => void;
  onPrepared: (item: CollectionImport, name: string) => void;
}) {
  const { t } = useTranslation('documents');
  const folder = useRef<HTMLInputElement>(null);
  const [name, setName] = useState('');
  const [chosen, setChosen] = useState<ReturnType<typeof pickFolder>>({
    picked: [],
    skipped: [],
  });
  const [progress, setProgress] = useState('');
  const ticket = useRef<Awaited<ReturnType<typeof collectionApi.create>> | undefined>(undefined);
  const sent = useRef(false);
  // What the server refused of the picked files, once it has answered.
  const [refusedFiles, setRefusedFiles] = useState<typeof chosen.skipped | undefined>(undefined);
  const choose = (list: FileList | null) => {
    if (!list?.length) return;
    setChosen(pickFolder([...list]));
    setName(target?.name ?? (list[0].webkitRelativePath?.split('/')[0] || list[0].name));
    ticket.current = undefined;
    sent.current = false;
    setRefusedFiles(undefined);
    upload.reset();
  };
  const upload = useMutation({
    mutationFn: async () => {
      if (chosen.picked.length > MAX_FILES) throw new Error(t('collection.tooManyFiles'));
      ticket.current ??= await collectionApi.create(
        projectId,
        name.trim(),
        chosen.picked,
        target?.id,
      );
      setRefusedFiles(ticket.current.skipped);
      if (!sent.current) {
        const refused = new Set(ticket.current.skipped.map((f) => f.path));
        await uploadFiles(
          projectId,
          ticket.current.import.id,
          chosen.picked.filter((f) => !refused.has(f.inFolder)),
          (done, total, fraction) =>
            setProgress(
              t('collection.uploadFiles', { done, total, percent: Math.round(fraction * 100) }),
            ),
        );
        sent.current = true;
      }
      const latest = await collectionApi.read(projectId, ticket.current.import.id);
      const item = ['uploaded', 'failed'].includes(latest.import.phase)
        ? await collectionApi.prepare(projectId, latest.import)
        : latest.import;
      onPrepared(item, name.trim());
      setChosen({ picked: [], skipped: [] });
      ticket.current = undefined;
      sent.current = false;
      setRefusedFiles(undefined);
    },
  });
  const skipped = refusedFiles ?? chosen.skipped;
  return (
    <Dialog
      open={open}
      title={target ? t('collection.update') : t('collection.add')}
      onClose={onClose}
    >
      <div className="collection-upload">
        <p>{t('collection.uploadHint')}</p>
        <div className="collection-upload-choices">
          <Button
            variant="secondary"
            disabled={upload.isPending}
            onClick={() => folder.current?.click()}
          >
            <FolderOpen size={16} />
            {t('collection.folder')}
          </Button>
        </div>
        <input
          ref={(element) => {
            folder.current = element;
            element?.setAttribute('webkitdirectory', '');
          }}
          type="file"
          multiple
          hidden
          aria-label={t('collection.folder')}
          onChange={(event) => {
            choose(event.target.files);
            event.target.value = '';
          }}
        />
        {!!chosen.picked.length && (
          <label className="field">
            <span>{t('collection.name')}</span>
            <input
              value={name}
              disabled={upload.isPending}
              onChange={(event) => setName(event.target.value)}
            />
            <small>{t('collection.fileCount', { count: chosen.picked.length })}</small>
          </label>
        )}
        <SkippedFiles files={skipped} />
        {upload.isPending && <p role="status">{progress}</p>}
        {upload.isError && <LoadError error={upload.error} />}
        <div className="edit-actions">
          <Button
            disabled={!chosen.picked.length || !name.trim() || upload.isPending}
            onClick={() => upload.mutate()}
          >
            {t('collection.prepare')}
          </Button>
        </div>
      </div>
    </Dialog>
  );
}

/** The files not uploaded or not read, each with why. */
function SkippedFiles({ files }: { files: SkippedFile[] }) {
  const { t } = useTranslation('documents');
  const shown = files.filter((f) => f.reason !== 'hidden');
  if (!shown.length) return null;
  return (
    <details className="collection-skipped">
      <summary>{t('collection.skippedFiles', { count: shown.length })}</summary>
      <ul>
        {shown.slice(0, 200).map((f) => (
          <li key={f.path}>
            <span>{f.path}</span>
            <small>
              {t(`collection.skipReason.${f.reason}` as never, {
                defaultValue: t('collection.skipReason.unsupported'),
              })}
            </small>
          </li>
        ))}
      </ul>
    </details>
  );
}

function CollectionContents({
  projectId,
  importId,
  canEdit,
  onImport,
}: {
  projectId: string;
  importId: string;
  canEdit: boolean;
  onImport: (id: string) => void;
}) {
  const { t } = useTranslation('documents');
  const cache = useQueryClient();
  const [offset, setOffset] = useState(0),
    [query, setQuery] = useState('');
  const [failures, setFailures] = useState(false),
    [removals, setRemovals] = useState<string[]>([]);
  const [documentId, setDocumentId] = useState('');
  const [directory, setDirectory] = useState('');
  const [tab, setTab] = useState<'documents' | 'summary' | 'search' | 'proposals' | 'tables'>(
    'documents',
  );
  const key = [...collectionKeys.imported(projectId, importId), offset, query, failures, directory];
  const live = useRealtimeQuery(
    projectId,
    'document_collection',
    collectionKeys.imported(projectId, importId),
    '',
    true,
    false,
  );
  const read = useQuery({
    queryKey: key,
    queryFn: () => collectionApi.read(projectId, importId, { offset, query, failures, directory }),
    refetchInterval: (q) =>
      liveInterval(
        live,
        working(q.state.data?.import),
        working(q.state.data?.import) ? 3000 : false,
      ),
  });
  const refresh = () => {
    void cache.invalidateQueries({ queryKey: collectionKeys.all(projectId) });
    void cache.invalidateQueries({ queryKey: keys.documents(projectId) });
  };
  const action = useMutation({
    mutationFn: (kind: 'analyze' | 'prepare' | 'cancel') =>
      kind === 'analyze'
        ? collectionApi.analyze(projectId, read.data!.import, removals)
        : collectionApi[kind](projectId, read.data!.import),
    onSettled: refresh,
  });
  if (read.isError) return <LoadError error={read.error} onRetry={() => void read.refetch()} />;
  if (!read.data) return <p role="status">{t('list.loading')}</p>;
  const view = read.data,
    item = view.import;
  if (documentId)
    return (
      <div className="collection-document">
        <DocumentDetail
          projectId={projectId}
          documentId={documentId}
          canEdit={canEdit}
          onBack={() => setDocumentId('')}
        />
      </div>
    );
  return (
    <div className="collection-content">
      {view.collection.active_import && view.collection.active_import !== item.id && (
        <Button variant="secondary" onClick={() => onImport(view.collection.active_import)}>
          {t('collection.currentVersion')}
        </Button>
      )}
      <div className="collection-progress" role="status">
        <strong>{t(`collection.phase.${item.phase}`)}</strong>
        <span>
          {t('collection.progress', {
            done: item.completed,
            total: item.total,
            failed: item.failed,
          })}
        </span>
        {working(item) && (
          <progress max={Math.max(1, item.total)} value={item.completed + item.failed} />
        )}
      </div>
      {item.error && <p className="form-error">{item.error}</p>}
      {action.isError && <LoadError error={action.error} />}
      {view.counts && (
        <p className="field-hint">
          {t('collection.changes', {
            added: view.counts.new,
            changed: view.counts.changed,
            unchanged: view.counts.unchanged,
            skipped: view.skipped_count ?? 0,
          })}
        </p>
      )}
      <SkippedFiles files={view.skipped ?? []} />
      {!!view.warnings?.length && (
        <details>
          <summary>{t('collection.warnings', { count: view.warnings.length })}</summary>
          <ul>
            {view.warnings.map((warning, index) => (
              <li key={index}>{warning}</li>
            ))}
          </ul>
        </details>
      )}
      {canEdit && (
        <div className="collection-actions">
          {['ready', 'review'].includes(item.phase) && (
            <Button
              disabled={action.isPending || (item.phase === 'review' && !item.failed)}
              onClick={() => action.mutate('analyze')}
            >
              {t(item.phase === 'review' ? 'collection.retry' : 'collection.analyze')}
            </Button>
          )}
          {item.phase === 'failed' && (
            <Button disabled={action.isPending} onClick={() => action.mutate('prepare')}>
              {t('collection.retryPrepare')}
            </Button>
          )}
          {['uploaded', 'ready', 'analyzing', 'failed'].includes(item.phase) && (
            <Button
              variant="secondary"
              disabled={action.isPending}
              onClick={() => action.mutate('cancel')}
            >
              {t('collection.cancel')}
            </Button>
          )}
        </div>
      )}
      {item.phase === 'ready' && !!view.missing?.length && (
        <details className="collection-removals">
          <summary>{t('collection.missing', { count: view.missing.length })}</summary>
          <p>{t('collection.keepMissing')}</p>
          {view.missing.map((unit) => (
            <label key={unit.path}>
              <input
                type="checkbox"
                checked={removals.includes(unit.path)}
                onChange={(event) =>
                  setRemovals((before) =>
                    event.target.checked
                      ? [...before, unit.path]
                      : before.filter((p) => p !== unit.path),
                  )
                }
              />
              {unit.path}
            </label>
          ))}
        </details>
      )}
      <div className="collection-tabs" role="group" aria-label={t('collection.views')}>
        {(['documents', 'summary', 'search', 'proposals', 'tables'] as const).map((kind) => (
          <button key={kind} type="button" aria-pressed={tab === kind} onClick={() => setTab(kind)}>
            {t(`collection.tabs.${kind}`)}
          </button>
        ))}
      </div>
      {tab === 'documents' && (
        <>
          <div className="collection-filters">
            <label>
              <Search size={15} />
              <input
                type="search"
                aria-label={t('collection.find')}
                placeholder={t('collection.find')}
                value={query}
                onChange={(event) => {
                  setQuery(event.target.value);
                  setOffset(0);
                }}
              />
            </label>
            <label>
              <input
                type="checkbox"
                checked={failures}
                onChange={(event) => {
                  setFailures(event.target.checked);
                  setOffset(0);
                }}
              />
              {t('collection.failedOnly')}
            </label>
          </div>
          <nav className="collection-path" aria-label={t('collection.folderPath')}>
            <button
              type="button"
              onClick={() => {
                setDirectory('');
                setOffset(0);
              }}
            >
              {t('collection.root')}
            </button>
            {directory
              .split('/')
              .filter(Boolean)
              .map((part, index, parts) => (
                <button
                  type="button"
                  key={index}
                  onClick={() => {
                    setDirectory(parts.slice(0, index + 1).join('/'));
                    setOffset(0);
                  }}
                >
                  {' '}
                  / {part}
                </button>
              ))}
          </nav>
          <div className="collection-folders">
            {view.directories?.map((folder) => (
              <button
                type="button"
                key={folder.path}
                onClick={() => {
                  setDirectory(folder.path);
                  setOffset(0);
                }}
              >
                <FolderOpen size={14} />
                {folder.name} <small>{folder.count}</small>
              </button>
            ))}
          </div>
          <ul className="collection-units">
            {view.items.map((unit) => (
              <li key={unit.document_id}>
                <button type="button" onClick={() => setDocumentId(unit.document_id)}>
                  <span>
                    <strong>{unit.title || unit.path}</strong>
                    <small>{unit.path}</small>
                    {!!Object.keys(unit.metadata ?? {}).length && (
                      <small className="collection-metadata">
                        {Object.entries(unit.metadata)
                          .filter(([name]) => name !== 'row_grouping')
                          .slice(0, 4)
                          .map(([name, value]) => `${name}: ${value}`)
                          .join(' · ')}
                      </small>
                    )}
                  </span>
                  <small>
                    {unit.document
                      ? documentProgress({ ...unit.document, queue_position: unit.queue_position })
                      : t('list.loading')}
                  </small>
                </button>
              </li>
            ))}
          </ul>
          <Pager offset={offset} total={view.total} onChange={setOffset} />
        </>
      )}
      {tab === 'summary' &&
        (item.phase === 'review' ? (
          <CollectionSummary projectId={projectId} importId={importId} onOpen={setDocumentId} />
        ) : (
          <p>{t('collection.afterAnalysis')}</p>
        ))}
      {tab === 'search' && (
        <CollectionSearch
          projectId={projectId}
          collectionId={view.collection.id}
          ready={!!view.collection.active_import || item.completed > 0}
          onOpen={setDocumentId}
        />
      )}
      {tab === 'proposals' &&
        (item.phase === 'review' ? (
          <CollectionProposals
            projectId={projectId}
            item={item}
            canEdit={canEdit && view.collection.active_import === item.id}
            onChanged={refresh}
          />
        ) : (
          <p>{t('collection.afterAnalysis')}</p>
        ))}
      {tab === 'tables' && (
        <CollectionTables projectId={projectId} importId={importId} tables={view.tables ?? []} />
      )}
    </div>
  );
}

function Pager({
  offset,
  total,
  onChange,
}: {
  offset: number;
  total: number;
  onChange: (value: number) => void;
}) {
  const { t } = useTranslation('documents');
  return (
    <nav className="collection-pager" aria-label={t('list.pages')}>
      <button
        aria-label={t('list.previous')}
        disabled={!offset}
        onClick={() => onChange(offset - 50)}
      >
        <ChevronLeft size={16} />
      </button>
      <span>
        {t('list.range', { from: total ? offset + 1 : 0, to: Math.min(total, offset + 50), total })}
      </span>
      <button
        aria-label={t('list.next')}
        disabled={offset + 50 >= total}
        onClick={() => onChange(offset + 50)}
      >
        <ChevronRight size={16} />
      </button>
    </nav>
  );
}

function CollectionProposals({
  projectId,
  item,
  canEdit,
  onChanged,
}: {
  projectId: string;
  item: CollectionImport;
  canEdit: boolean;
  onChanged: () => void;
}) {
  const { t } = useTranslation('documents');
  const [offset, setOffset] = useState(0);
  const [selection, setSelection] = useState<{
    values: Record<string, string>;
    automatic: Record<string, string[]>;
    required: Record<string, string[]>;
    options: Record<string, BundleProposal['alternatives'][number]>;
  }>({ values: {}, automatic: {}, required: {}, options: {} });
  const selected = selection.values;
  const [showDone, setShowDone] = useState(false);
  const [selectedFor, setSelectedFor] = useState<string | null>(null);
  useRealtimeQuery(
    projectId,
    'knowledge',
    collectionKeys.imported(projectId, item.id),
    '',
    true,
    false,
  );
  const list = useQuery({
    queryKey: [...collectionKeys.imported(projectId, item.id), 'proposals', offset, showDone],
    queryFn: () => collectionApi.proposals(projectId, item.id, offset, showDone),
  });
  const token = list.data?.review_token ?? null;
  const stale = Object.keys(selected).length > 0 && selectedFor !== token;
  const choose = (
    id: string,
    value: string,
    required: NonNullable<BundleProposal['alternatives'][number]['requires']> = [],
    owner?: string,
    option?: BundleProposal['alternatives'][number],
  ) => {
    setSelection((before) => {
      const next = stale
        ? ({ values: {}, automatic: {}, required: {}, options: {} } as typeof before)
        : {
            values: { ...before.values },
            automatic: { ...before.automatic },
            required: { ...before.required },
            options: { ...before.options },
          };
      if (!owner) {
        for (const [dependency, owners] of Object.entries(next.automatic)) {
          const remaining = owners.filter((parent) => parent !== id);
          if (!remaining.length) {
            delete next.automatic[dependency];
            delete next.values[dependency];
          } else next.automatic[dependency] = remaining;
        }
        delete next.automatic[id];
        delete next.required[id];
        delete next.options[id];
      }
      const wasManual = Boolean(next.values[id] && !next.automatic[id]);
      if (value) {
        next.values[id] = value;
        if (owner && !wasManual)
          next.automatic[id] = [
            ...new Set([
              ...(next.automatic[id] ?? []),
              owner,
              ...Object.entries(next.required)
                .filter(
                  ([parent, dependencies]) => next.values[parent] && dependencies.includes(id),
                )
                .map(([parent]) => parent),
            ]),
          ];
        if (!owner && required.length) next.required[id] = required.map((need) => need.group_id);
        if (!owner && option) next.options[id] = option;
      } else {
        delete next.values[id];
        delete next.automatic[id];
      }
      for (const need of required) {
        if (value && next.values[need.group_id] && next.automatic[need.group_id]) {
          next.automatic[need.group_id] = [...new Set([...next.automatic[need.group_id], id])];
        } else if (value && need.alternatives.length === 1) {
          const only = need.alternatives[0];
          if (!only.state || ['new', 'pending'].includes(only.state)) {
            if (!next.values[need.group_id]) {
              next.values[need.group_id] = only.id;
              next.automatic[need.group_id] = [id];
            } else if (next.automatic[need.group_id]) {
              next.automatic[need.group_id] = [...new Set([...next.automatic[need.group_id], id])];
            }
          }
        }
      }
      return next;
    });
    setSelectedFor(token);
  };
  const send = useMutation({
    mutationFn: () =>
      collectionApi.propose(
        projectId,
        list.data?.import ?? item,
        selected,
        selectedFor ?? undefined,
      ),
    onSuccess: () => {
      setSelection({ values: {}, automatic: {}, required: {}, options: {} });
      onChanged();
    },
  });
  if (list.data?.review_registry)
    return <KnowledgeReviewInbox projectId={projectId} canEdit={canEdit} />;
  if (list.isError) return <LoadError error={list.error} onRetry={() => void list.refetch()} />;
  return (
    <div>
      <p>{t('collection.reviewHint')}</p>
      <label>
        <input
          type="checkbox"
          checked={showDone}
          onChange={(event) => {
            setShowDone(event.target.checked);
            setOffset(0);
          }}
        />
        {t('collection.showResolved')}
      </label>
      <RejectionMemory projectId={projectId} canEdit={canEdit} />
      <p className="field-hint">{t('collection.familyHint')}</p>
      {stale && (
        <p role="status" className="form-error">
          {t('collection.reviewChanged')}
        </p>
      )}
      {!!(list.data?.counts?.pending ?? item.change_ids.length) && (
        <p role="status">
          {t('collection.reviewCreated', {
            count: list.data?.counts?.pending ?? item.change_ids.length,
          })}
        </p>
      )}
      <ul className="collection-proposals">
        {list.data?.items.map((group: BundleProposal) => (
          <li key={group.id}>
            <strong>
              {String(
                group.alternatives[0]?.value.label ||
                  group.alternatives[0]?.value.term ||
                  group.name,
              )}
            </strong>
            {group.conflict && <em>{t('collection.conflict')}</em>}
            {group.alternatives.map((option) => (
              <div key={option.id}>
                <label>
                  <input
                    type="checkbox"
                    disabled={
                      !canEdit ||
                      (option.state !== 'choose' &&
                        proposalState(option, selected, selected[group.id] === option.id) !==
                          'new' &&
                        selected[group.id] !== option.id)
                    }
                    checked={!stale && selected[group.id] === option.id}
                    onChange={(event) =>
                      choose(
                        group.id,
                        event.target.checked ? option.id : '',
                        option.requires,
                        undefined,
                        option,
                      )
                    }
                  />
                  <span>
                    {String(
                      option.value.meaning ||
                        option.value.description ||
                        option.value.label ||
                        group.name,
                    )}
                    {option.state && (
                      <small>
                        {t(
                          `collection.reviewState.${proposalState(option, selected, selected[group.id] === option.id)}`,
                        )}
                      </small>
                    )}
                    {option.blocked_reason === 'literal_variants' && (
                      <small>{t('collection.literalVariants')}</small>
                    )}
                    <small>
                      {t('collection.evidence', {
                        count: option.evidence_count ?? option.evidence.length,
                      })}
                    </small>
                    {option.original_families != null && (
                      <small>
                        {t('collection.families', {
                          files: option.source_count ?? option.sources?.length ?? 0,
                          families: option.original_families,
                          unknown: option.unclassified_sources ?? 0,
                        })}
                      </small>
                    )}
                    <small>
                      {option.sources
                        ?.slice(0, 5)
                        .map((source) => source.path)
                        .join(' / ')}
                    </small>
                  </span>
                </label>
                {token && (option.source_count ?? 0) > 5 && (
                  <ProposalSources
                    projectId={projectId}
                    importId={item.id}
                    groupId={group.id}
                    alternativeId={option.id}
                    token={token}
                  />
                )}
                {option.requires?.map((need) => (
                  <label key={need.group_id} className="field-hint">
                    {t('collection.requires', { name: need.name })}
                    <select
                      aria-label={t('collection.requiredChoice', { name: need.name })}
                      disabled={
                        !canEdit ||
                        stale ||
                        selected[group.id] !== option.id ||
                        (option.state != null && !['new', 'choose'].includes(option.state))
                      }
                      value={stale ? '' : (selected[need.group_id] ?? '')}
                      onChange={(event) => choose(need.group_id, event.target.value, [], group.id)}
                    >
                      <option value="">{t('collection.chooseRequired')}</option>
                      {need.alternatives.map((alternative) => (
                        <option
                          key={alternative.id}
                          value={alternative.id}
                          disabled={
                            alternative.state != null &&
                            !['new', 'pending'].includes(alternative.state)
                          }
                        >
                          {String(
                            alternative.value.description || alternative.value.label || need.name,
                          )}
                        </option>
                      ))}
                    </select>
                  </label>
                ))}
                {option.requires?.some((need) => need.alternatives.length > 1) &&
                  option.combinations?.map((combination) => (
                    <small key={JSON.stringify(combination.selection)}>
                      {t('collection.reviewCombination', {
                        definitions: (option.requires ?? [])
                          .map((need) => {
                            const value = need.alternatives.find(
                              (alternative) =>
                                alternative.id === combination.selection[need.group_id],
                            )?.value;
                            return String(value?.description || value?.label || need.name);
                          })
                          .join(' / '),
                        state: t(`collection.reviewState.${combination.state}`),
                      })}
                    </small>
                  ))}
              </div>
            ))}
          </li>
        ))}
      </ul>
      <Pager offset={offset} total={list.data?.total ?? 0} onChange={setOffset} />
      {send.isError && <LoadError error={send.error} />}
      {canEdit && (
        <Button
          disabled={
            !Object.keys(selected).length ||
            stale ||
            send.isPending ||
            Object.values(selection.required).some((names) =>
              names.some((name) => !selected[name]),
            ) ||
            Object.entries(selection.options).some(
              ([id, option]) =>
                Boolean(selected[id]) && proposalState(option, selected, true) !== 'new',
            )
          }
          onClick={() => send.mutate()}
        >
          {t('collection.propose', { count: Object.keys(selected).length })}
        </Button>
      )}
    </div>
  );
}

function ProposalSources({
  projectId,
  importId,
  groupId,
  alternativeId,
  token,
}: {
  projectId: string;
  importId: string;
  groupId: string;
  alternativeId: string;
  token: string;
}) {
  const { t } = useTranslation('documents');
  const [open, setOpen] = useState(false);
  const query = useInfiniteQuery({
    queryKey: [
      ...collectionKeys.imported(projectId, importId),
      'proposal-sources',
      groupId,
      alternativeId,
      token,
    ],
    initialPageParam: 0,
    queryFn: ({ pageParam }) =>
      collectionApi.proposalSources(projectId, importId, groupId, alternativeId, token, pageParam),
    getNextPageParam: (page) => page.next ?? undefined,
    enabled: open,
    retry: false,
  });
  return (
    <>
      <Button variant="secondary" onClick={() => setOpen(true)}>
        {t('collection.allSources')}
      </Button>
      <Dialog open={open} title={t('collection.allSources')} onClose={() => setOpen(false)}>
        <p>{t('collection.familyHint')}</p>
        {query.error && <LoadError error={query.error} />}
        <ul>
          {query.data?.pages.flatMap((page) =>
            page.items.map((source) => (
              <li key={`${source.document_id}:${source.analysis_version}`}>
                {source.path} ·{' '}
                {source.family
                  ? t('collection.family', { number: source.family })
                  : t('collection.familyUnknown')}
              </li>
            )),
          )}
        </ul>
        {query.hasNextPage && (
          <Button disabled={query.isFetchingNextPage} onClick={() => void query.fetchNextPage()}>
            {t('collection.moreSources')}
          </Button>
        )}
      </Dialog>
    </>
  );
}

function CollectionSearch({
  projectId,
  collectionId,
  ready,
  onOpen,
}: {
  projectId: string;
  collectionId: string;
  ready: boolean;
  onOpen: (id: string) => void;
}) {
  const { t } = useTranslation('documents');
  const [query, setQuery] = useState('');
  const search = useMutation({
    mutationFn: (cursor: string) =>
      collectionApi.search(projectId, collectionId, query.trim(), cursor),
  });
  return (
    <div>
      <form
        className="collection-filters"
        onSubmit={(event) => {
          event.preventDefault();
          if (ready && query.trim()) search.mutate('');
        }}
      >
        <input
          aria-label={t('collection.semanticSearch')}
          value={query}
          onChange={(event) => {
            setQuery(event.target.value);
            search.reset();
          }}
          placeholder={t('collection.semanticSearch')}
        />
        <Button type="submit" disabled={!ready || !query.trim() || search.isPending}>
          {t('collection.search')}
        </Button>
      </form>
      {!ready && <p>{t('collection.afterAnalysis')}</p>}
      {search.isError && <LoadError error={search.error} />}
      <ul className="collection-units">
        {search.data?.matches.map((match, index) => (
          <li key={`${match.document_id}-${index}`}>
            <button onClick={() => onOpen(match.document_id)}>
              <span>
                <strong>{match.source?.path || match.name}</strong>
                <small>{match.evidence.quote}</small>
              </span>
            </button>
          </li>
        ))}
      </ul>
      {search.data?.incomplete && <p>{t('collection.partialSearch')}</p>}
      {search.data?.next_cursor && (
        <Button
          variant="secondary"
          disabled={search.isPending}
          onClick={() => search.mutate(search.data!.next_cursor)}
        >
          {t('collection.moreSearch')}
        </Button>
      )}
    </div>
  );
}

function CollectionTables({
  projectId,
  importId,
  tables,
}: {
  projectId: string;
  importId: string;
  tables: BundleTable[];
}) {
  const { t } = useTranslation('documents');
  const [path, setPath] = useState(tables[0]?.path ?? ''),
    [group, setGroup] = useState(''),
    [offset, setOffset] = useState(0);
  const table = tables.find((item) => item.path === path);
  const rows = useQuery({
    queryKey: [...collectionKeys.imported(projectId, importId), 'records', path, group, offset],
    queryFn: () => collectionApi.records(projectId, importId, path, offset, group),
    enabled: !!path,
  });
  if (!tables.length) return <p>{t('collection.noTables')}</p>;
  return (
    <div>
      <div className="collection-filters">
        <select
          aria-label={t('collection.table')}
          value={path}
          onChange={(event) => {
            setPath(event.target.value);
            setGroup('');
            setOffset(0);
          }}
        >
          {tables.map((item) => (
            <option key={item.path} value={item.path}>
              {item.path} ({item.rows})
            </option>
          ))}
        </select>
        <select
          aria-label={t('collection.groupBy')}
          value={group}
          onChange={(event) => {
            setGroup(event.target.value);
            setOffset(0);
          }}
        >
          <option value="">{t('collection.rawRows')}</option>
          {table?.columns.map((column) => (
            <option key={column} value={column}>
              {column}
            </option>
          ))}
        </select>
      </div>
      {table?.grouping?.row_grouping && (
        <p className="field-hint">
          {t('collection.grouping')}: {table.grouping.row_grouping}
        </p>
      )}
      {rows.isError && <LoadError error={rows.error} onRetry={() => void rows.refetch()} />}
      <div className="collection-table">
        <table>
          <thead>
            <tr>
              {rows.data?.columns.map((column) => (
                <th key={column}>{column}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.data?.rows.map((row, index) => (
              <tr key={index}>
                {rows.data?.columns.map((column) => (
                  <td key={column}>{String(row[column] ?? '')}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <Pager offset={offset} total={rows.data?.total ?? 0} onChange={setOffset} />
    </div>
  );
}

function CollectionSummary({
  projectId,
  importId,
  onOpen,
}: {
  projectId: string;
  importId: string;
  onOpen: (id: string) => void;
}) {
  const { t } = useTranslation('documents');
  const [offset, setOffset] = useState(0);
  const summary = useQuery({
    queryKey: [...collectionKeys.imported(projectId, importId), 'summary', offset],
    queryFn: () => collectionApi.summary(projectId, importId, offset),
  });
  if (summary.isError)
    return <LoadError error={summary.error} onRetry={() => void summary.refetch()} />;
  if (!summary.data) return <p role="status">{t('list.loading')}</p>;
  return (
    <section>
      <p>
        {t('collection.overviewCounts', {
          count: summary.data.summary.documents,
          conflicts: summary.data.summary.conflicts,
        })}
      </p>
      <div className="collection-types">
        {Object.entries(summary.data.summary.types ?? {}).map(([name, count]) => (
          <span key={name}>
            {name} · {count}
          </span>
        ))}
      </div>
      <ul className="collection-units">
        {summary.data.items.map((item) => (
          <li key={item.document_id}>
            <button onClick={() => onOpen(item.document_id)}>
              <span>
                <strong>{item.title}</strong>
                <small>{item.summary}</small>
              </span>
            </button>
          </li>
        ))}
      </ul>
      <Pager offset={offset} total={summary.data.total} onChange={setOffset} />
    </section>
  );
}
