import { LoadError } from '../../components/LoadError';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ArrowLeft,
  ExternalLink,
  LoaderCircle,
  RefreshCw,
  Sparkles,
  Trash2,
  X,
} from 'lucide-react';
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { refetchWhile } from '../../lib/activity';
import {
  analysisStarted,
  asRead,
  documentKind,
  documentProgress,
  documentsApi,
  stageLabel,
  type DocumentRecord,
  type Box,
} from '../../lib/documents';
import type {} from '../../lib/knowledge';
import { useKnowledge } from '../source/KnowledgeView';
import { useSteward } from '../project/StewardDock';
import { DocumentViewer } from './DocumentViewer';
import { DocumentAnalysisPanel } from './DocumentAnalysisPanel';
import { evidenceOf, marksFor, seenAt, type Chosen, type Tab } from './document-marks';
import { DocumentWorking } from './DocumentWorking';
import { jobError } from '../../lib/jobs';
import { keys } from '../../lib/query-keys';
import { useRealtimeQuery } from '../../lib/useRealtime';
import { liveInterval } from '../../lib/realtime';

const segmentQuery = (projectId: string, documentId: string, index: number, version?: number) => ({
  queryKey: [...keys.documentPart(projectId, documentId, 'segment', index), version ?? 'legacy'],
  queryFn: async () =>
    (await documentsApi.segments(projectId, documentId, index, 1, version)).segments[0],
  staleTime: Infinity, // a segment of an analysed document does not change
});

/** The segment shown, with the ones either side fetched ahead, never the whole document. */
function useSegment(
  projectId: string,
  documentId: string,
  index: number | null,
  count: number,
  version?: number,
) {
  const queryClient = useQueryClient();
  useEffect(() => {
    if (index === null) return;
    for (const near of [index - 1, index + 1]) {
      if (near >= 0 && near < count) {
        void queryClient.prefetchQuery(segmentQuery(projectId, documentId, near, version));
      }
    }
  }, [queryClient, projectId, documentId, index, count, version]);
  return useQuery({
    ...segmentQuery(projectId, documentId, index ?? 0, version),
    enabled: index !== null,
  });
}

/** The words a choice rests on, so the viewer can go to the page they are on. */
/** The panel's close, beside the list: it closes rather than going back. */
function PanelClose({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation('documents');
  return (
    <button
      type="button"
      className="document-panel-close"
      aria-label={t('detail.close')}
      onClick={onClose}
    >
      <X size={17} aria-hidden="true" />
    </button>
  );
}

export function DocumentDetail({
  projectId,
  documentId,
  canEdit,
  onBack,
  closeable = false,
  usage,
  onOpenDocument,
}: {
  projectId: string;
  documentId: string;
  canEdit: boolean;
  onBack: () => void;
  /** Beside the list, as a panel of its own: it closes rather than going back. */
  closeable?: boolean;
  usage?: { source_id: string; source_name: string }[];
  /** Opens another document (one it is connected to) in its place. */
  onOpenDocument?: (documentId: string) => void;
}) {
  const { t } = useTranslation('documents');
  const queryClient = useQueryClient();
  const knowledge = useKnowledge(projectId);
  const [tab, setTab] = useState<Tab>('summary');
  const [sourceFocused, setSourceFocused] = useState(false);
  const [chosen, setChosen] = useState<Chosen>(null);
  const openSteward = useSteward();
  const [confirming, setConfirming] = useState(false);
  // While it is analysed, the analysis before is put away, until asked for.
  const [showPrevious, setShowPrevious] = useState(false);
  const live = useRealtimeQuery(
    projectId,
    'document',
    keys.document(projectId, documentId),
    documentId,
  );
  const doc = useQuery({
    queryKey: keys.document(projectId, documentId),
    queryFn: async () => asRead(await documentsApi.get(projectId, documentId)),
    refetchInterval: (query) => {
      const running =
        query.state.data?.status === 'processing' || query.state.data?.status === 'uploaded';
      return liveInterval(live, running, refetchWhile(running));
    },
  });
  const analysed = doc.data?.analysis_version !== null && doc.data?.analysis_version !== undefined;
  const contentVersion =
    doc.data?.content_version != null ? (doc.data.analysis_version ?? undefined) : undefined;
  const outline = useQuery({
    queryKey: keys.documentPart(projectId, documentId, 'outline', doc.data?.analysis_version),
    queryFn: () => documentsApi.outline(projectId, documentId, contentVersion),
    enabled: analysed,
    retry: false,
  });
  const [page, setPageState] = useState<number | null>(null);
  // A figure of the page shown that its reading pointed out; cleared with the page.
  const [figure, setFigure] = useState<Box | undefined>();
  const setPage = (next: number | null) => {
    setPageState(next);
    setFigure(undefined);
  };
  const items = outline.data?.items ?? [];
  // Open where the analysis found something, or at the start.
  const at = page ?? items.find((i) => i.evidence > 0)?.index ?? items[0]?.index ?? null;
  const segment = useSegment(projectId, documentId, at, items.length, contentVersion);
  const analysis = useQuery({
    queryKey: keys.documentPart(projectId, documentId, 'analysis', doc.data?.analysis_version),
    queryFn: () => documentsApi.analysis(projectId, documentId, contentVersion),
    enabled: analysed,
  });
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: keys.documents(projectId) });
    void queryClient.invalidateQueries({ queryKey: keys.document(projectId, documentId) });
  };
  const reanalyze = useMutation({
    mutationFn: (instructions: string) =>
      documentsApi.reanalyze(projectId, documentId, instructions),
    // Started: it is running from now, shown so at once and read until it settles,
    // whatever a trailing read says.
    onSuccess: (answered) => {
      if (doc.data) analysisStarted(doc.data);
      const running = asRead(answered);
      queryClient.setQueryData(keys.document(projectId, documentId), running);
      queryClient.setQueryData<{ documents: DocumentRecord[] }>(
        keys.documents(projectId),
        (list) =>
          // Merged: the list's own fields (its connections, its place in line) stay.
          list && {
            documents: list.documents.map((d) => (d.id === running.id ? { ...d, ...running } : d)),
          },
      );
      setAsking(false);
      refresh();
    },
  });
  // Analyzing again first asks what to look for this time (optional).
  const [asking, setAsking] = useState(false);
  const [instructions, setInstructions] = useState('');
  const remove = useMutation({
    mutationFn: () => documentsApi.remove(projectId, documentId),
    onSuccess: () => {
      refresh();
      onBack();
    },
  });
  const openFile = async () => {
    const file = await documentsApi.file(projectId, documentId);
    window.open(file.url, '_blank', 'noopener');
  };

  if (!doc.data) {
    return (
      <div className="document-detail-loading">
        {closeable && <PanelClose onClose={onBack} />}
        {doc.isError ? (
          <LoadError error={doc.error} onRetry={() => void doc.refetch()} />
        ) : (
          <div role="status">
            <LoaderCircle size={22} aria-hidden="true" />
            <p>{t('detail.loading')}</p>
          </div>
        )}
      </div>
    );
  }
  const d = doc.data;
  const working = d.status === 'processing' || d.status === 'uploaded';
  const choose = (next: Chosen, to?: Tab) => {
    setChosen(next);
    if (to) setTab(to);
    // A claim on another page takes the viewer there.
    const where = analysis.data ? evidenceOf(analysis.data, next) : [];
    if (where.length && !where.some((e) => e.segment === at || seenAt(e) === at))
      setPage(seenAt(where[0]));
  };

  return (
    <div className="document-detail">
      <header className="document-head">
        {closeable ? (
          <PanelClose onClose={onBack} />
        ) : (
          <button type="button" className="sources-modal-back" onClick={onBack}>
            <ArrowLeft size={15} aria-hidden="true" />
            {t('detail.backToList')}
          </button>
        )}
        <div className="document-title">
          <h3>{d.name}</h3>
          <span className="document-status" data-status={d.status}>
            {working && <span className="activity-dot" aria-hidden="true" />}
            {documentProgress(d)}
          </span>
        </div>
        <p className="document-meta">
          {t('detail.meta', { kind: documentKind(d), segments: d.segments })}
          {analysis.data &&
            t('detail.metaAnalysis', {
              version: analysis.data.version,
              knowledge: analysis.data.knowledge_version ?? '—',
              model: analysis.data.model,
            })}
        </p>
        {usage && (
          <p className="document-purpose-note">
            {t('list.connectionMaterial', {
              name: usage.map((c) => c.source_name).join(' · ') || t('list.unconnected'),
            })}{' '}
            · {t('detail.usedForConnection')}
          </p>
        )}
        {d.source && (
          <p className="document-purpose-note">
            {d.source.path} · {t('collection.managedDocument')}
          </p>
        )}
        <div className="document-actions">
          <Button variant="secondary" onClick={() => void openFile()}>
            <ExternalLink size={14} aria-hidden="true" />
            {t('detail.openOriginal')}
          </Button>
          {canEdit && (
            <>
              <Button
                variant="secondary"
                aria-expanded={asking}
                disabled={working || reanalyze.isPending || !!d.source}
                onClick={() => {
                  // Start from what the current analysis was asked to look for.
                  if (!asking) setInstructions(d.instructions ?? '');
                  setAsking(!asking);
                }}
              >
                <RefreshCw size={14} aria-hidden="true" />
                {t('detail.reanalyze')}
              </Button>
              {confirming ? (
                <Button
                  variant="secondary"
                  className="document-delete"
                  onClick={() => remove.mutate()}
                  disabled={remove.isPending || working || usage !== undefined || !!d.source}
                >
                  <Trash2 size={14} aria-hidden="true" />
                  {t('detail.confirmDelete')}
                </Button>
              ) : (
                <Button
                  variant="secondary"
                  disabled={working || usage !== undefined || !!d.source}
                  title={usage ? t('detail.usedForConnection') : undefined}
                  onClick={() => setConfirming(true)}
                >
                  <Trash2 size={14} aria-hidden="true" />
                  {t('detail.delete')}
                </Button>
              )}
            </>
          )}
          {analysis.data && (
            <Button
              variant="secondary"
              className="document-discuss"
              title={t('analysis.discussNote')}
              onClick={() =>
                openSteward({
                  about: { kind: 'document', id: documentId, title: d.name },
                  seed: t('detail.stewardSeed'),
                })
              }
            >
              <Sparkles size={15} aria-hidden="true" />
              {t('analysis.discussTitle')}
            </Button>
          )}
        </div>
        {asking && (
          <form
            className="document-reanalysis"
            onSubmit={(event) => {
              event.preventDefault();
              reanalyze.mutate(instructions);
            }}
          >
            <label>
              <span>{t('detail.instructions')}</span>
              <textarea
                value={instructions}
                maxLength={2000}
                rows={3}
                placeholder={t('detail.instructionsHint')}
                onChange={(event) => setInstructions(event.target.value)}
              />
            </label>
            <div className="document-reanalysis-actions">
              <Button variant="ghost" onClick={() => setAsking(false)}>
                {t('detail.cancel')}
              </Button>
              <Button type="submit" disabled={reanalyze.isPending}>
                <RefreshCw size={14} aria-hidden="true" />
                {t('detail.reanalyzeStart')}
              </Button>
            </div>
          </form>
        )}
        {(reanalyze.isError || remove.isError) && (
          <p className="form-error" role="alert">
            {(reanalyze.error ?? remove.error)?.message}
          </p>
        )}
      </header>

      {working && (
        // Where its results would be, while it is analysed: how far it has come.
        <DocumentWorking
          doc={d}
          previous={analysed}
          showingPrevious={showPrevious}
          onShowPrevious={() => setShowPrevious((v) => !v)}
        />
      )}
      {d.status === 'failed' && (
        <div className="document-failed" role="alert">
          <strong>
            {d.stage ? t('detail.failedAt', { stage: stageLabel(d.stage) }) : t('detail.failed')}
          </strong>
          <pre>{jobError(d.error)}</pre>
        </div>
      )}

      {analysed && outline.isError && (
        <div className="document-note" role="status">
          <strong>{t('detail.legacyTitle')}</strong>
          <span>{t('detail.legacyBody')}</span>
        </div>
      )}
      {(!working || showPrevious) && analysis.data && outline.data && at !== null && (
        <div className="document-body" data-source-focused={sourceFocused || undefined}>
          <DocumentViewer
            projectId={projectId}
            documentId={documentId}
            version={contentVersion}
            outline={items}
            at={at}
            segment={segment.data}
            mediaType={d.media_type}
            marks={marksFor(analysis.data, chosen)}
            sourceFocused={sourceFocused}
            onFocusSource={() => setSourceFocused((value) => !value)}
            onGo={setPage}
            figure={figure}
            onPick={(id) => {
              setSourceFocused(false);
              const [kind, rest] = id.split(':') as [NonNullable<Chosen>['kind'], string];
              choose({ kind, id: rest }, kind === 'entity' ? 'entities' : undefined);
            }}
          />
          <aside
            hidden={sourceFocused}
            className="knowledge-inspector document-analysis"
            aria-label={t('detail.analysisResult')}
          >
            <DocumentAnalysisPanel
              projectId={projectId}
              documentId={documentId}
              analysis={analysis.data}
              pageAnalysis={segment.data?.analysis}
              pageSegment={segment.data}
              version={contentVersion}
              onShowFigure={(box) => {
                setFigure(box);
                setSourceFocused(false);
              }}
              snapshot={knowledge.data?.snapshot}
              canEdit={canEdit}
              tab={tab}
              chosen={chosen}
              onTab={setTab}
              onChoose={choose}
              onOpenDocument={onOpenDocument}
            />
          </aside>
        </div>
      )}
    </div>
  );
}
