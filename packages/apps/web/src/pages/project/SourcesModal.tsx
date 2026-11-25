import { ArrowLeft, ArrowRight, Plus } from 'lucide-react';
import { useState, type CSSProperties } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { WindowBoundary } from '../../components/WindowBoundary';
import { runProgress, type AnalysisRun } from '../../lib/analyses';
import { connectionOf, sourceSummary, type Connection, type SourceView } from '../../lib/sources';
import { useLatestAnalysis } from '../source/AnalysisProgress';
import { DocumentsView } from '../documents/DocumentsView';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { DefinitionsView } from './DefinitionsView';
import type { AnswerTrace } from '../source/knowledge-search';
import { KnowledgeView } from '../source/KnowledgeView';
import { SourceDetail } from '../source/SourceDetail';
import { SourceSettingsButton, SourceSettingsDialog } from '../source/SourceSettingsDialog';
import type { View } from '../source/knowledge-focus';
import { CONNECTION_ICON } from './connection-icon';
import { displayValue, type SourceKind, type SourceSummary } from './KnowledgePanel';
import '../../components/popup-scroll.css';

const COMING: Partial<Record<SourceKind, 'modal.comingApis'>> = {
  apis: 'modal.comingApis',
};

function ConnectionIcon({ connection }: { connection: Connection }) {
  const Icon = CONNECTION_ICON[connection];
  return <Icon size={20} aria-hidden="true" />;
}

function SourceStatus({ projectId, sourceId }: { projectId: string; sourceId: string }) {
  const { t } = useTranslation('sources');
  const run = useLatestAnalysis(projectId, sourceId).data;
  if (!run) return null;
  return (
    <span className="source-status" data-status={run.status}>
      <span className="activity-dot" aria-hidden="true" />
      {run.status === 'running'
        ? t('status.running', { progress: runProgress(run) })
        : run.status === 'succeeded'
          ? t('status.succeeded', { version: run.knowledge_version ?? '' })
          : t('status.failed')}
    </span>
  );
}

function DatabaseView({
  projectId,
  sources,
  canEdit,
  canManage,
  onConnect,
  onOpen,
}: {
  projectId: string;
  sources: SourceView[] | undefined;
  canEdit: boolean;
  canManage: boolean;
  onConnect: () => void;
  onOpen: (sourceId: string) => void;
}) {
  const { t } = useTranslation(['sources', 'common']);
  // One settings dialog for the list, of the card whose gear opened it. It stays mounted
  // closed, so closing it gives the focus back to that gear.
  const [settingsId, setSettingsId] = useState<string>();
  const [settingsOpen, setSettingsOpen] = useState(false);
  if (!sources) return <p className="page-status">{t('common:loading')}</p>;
  const settingsOf = sources.find((source) => source.id === settingsId);
  return (
    <>
      {sources.length === 0 ? (
        <p className="sources-empty-copy">{t('modal.empty')}</p>
      ) : (
        <ul className="database-rows">
          {sources.map((source) => (
            <li key={source.id} className="database-row">
              <ConnectionIcon connection={connectionOf(source)} />
              <span>
                <span className="database-row-title">
                  <strong>{source.name}</strong>
                </span>
                <small>{sourceSummary(source)}</small>
                <span className="database-row-status">
                  <SourceStatus projectId={projectId} sourceId={source.id} />
                  <em className="database-kind">
                    {t(`connect.method.${connectionOf(source)}.title`)}
                  </em>
                </span>
              </span>
              <div className="database-row-actions">
                <SourceSettingsButton
                  label={t('settings.title', { name: source.name })}
                  onClick={() => {
                    setSettingsId(source.id);
                    setSettingsOpen(true);
                  }}
                />
                <Button variant="secondary" onClick={() => onOpen(source.id)}>
                  {t('modal.openSource')}
                  <ArrowRight size={15} aria-hidden="true" />
                </Button>
              </div>
            </li>
          ))}
        </ul>
      )}
      {settingsOf && (
        <SourceSettingsDialog
          projectId={projectId}
          source={settingsOf}
          open={settingsOpen}
          onClose={() => setSettingsOpen(false)}
          canEdit={canEdit}
          canManage={canManage}
          onDeleted={() => setSettingsOpen(false)}
        />
      )}
      {canEdit && (
        <div className="sources-modal-actions">
          <Button variant={sources.length === 0 ? 'primary' : 'secondary'} onClick={onConnect}>
            <Plus size={16} aria-hidden="true" />
            {t('modal.connect')}
          </Button>
        </div>
      )}
    </>
  );
}

/** What the window shows: the sources (a kind of them), or the knowledge graph. */
export type ModalView = SourceKind | 'knowledge';

export function SourcesModal({
  projectId,
  open,
  selected,
  knowledgeAt,
  knowledgeVersion,
  knowledgeTrace,
  running,
  sourceId,
  origin,
  items,
  sources,
  snapshot,
  snapshotError,
  onRetrySnapshot,
  canEdit,
  canManage = false,
  onSelect,
  onOpenSource,
  onClose,
  onConnect,
  onAsk,
}: {
  projectId: string;
  open: boolean;
  selected: ModalView | undefined;
  /** Where the knowledge graph opens (a concept, a list). */
  knowledgeAt?: View;
  /** The knowledge opens on this version, with what it changed. */
  knowledgeVersion?: number;
  /** The knowledge opens lit with what an answer was counted from. */
  knowledgeTrace?: AnswerTrace;
  running?: AnalysisRun;
  /** A source opened from the database list. */
  sourceId: string | undefined;
  origin: CSSProperties;
  items: SourceSummary[];
  sources: SourceView[] | undefined;
  /** The active knowledge: the concepts its people defined. Null when none is applied yet,
   * undefined while it is read. */
  snapshot?: KnowledgeSnapshot | null;
  /** Why reading the active knowledge failed, and a way to read it again. */
  snapshotError?: unknown;
  onRetrySnapshot?: () => void;
  canEdit: boolean;
  /** The project's owners: they change a source's settings. */
  canManage?: boolean;
  onSelect: (kind: ModalView | undefined) => void;
  onOpenSource: (sourceId: string | undefined) => void;
  onClose: () => void;
  onConnect: () => void;
  /** Asks a question in the conversation, from what is explored in the window. */
  onAsk?: (question: string) => void;
}) {
  const { t } = useTranslation('sources');
  const chosen = items.find((item) => item.kind === selected);
  // A document opened from the knowledge graph opens in the documents view.
  const [document, setDocument] = useState<string | null>(null);
  const source = sources?.find((s) => s.id === sourceId);
  const knowledge = selected === 'knowledge';
  // Documents open narrow; a document opens beside the list, the two side by side.
  const [reading, setReading] = useState(false);
  const documents = !sourceId && chosen?.kind === 'documents';
  // Definitions open wide too: their list beside the one picked, each scrolling on its own.
  const wide = Boolean(sourceId) || knowledge || (!sourceId && chosen?.kind === 'definitions');
  return (
    <Dialog
      open={open}
      title={
        source?.name ??
        (knowledge ? t('modal.knowledgeGraph') : (chosen?.title ?? t('modal.sources')))
      }
      onClose={onClose}
      className={`sources-modal${wide ? ' sources-modal-wide' : ''}${
        documents ? ` sources-modal-documents${reading ? ' sources-modal-stage' : ''}` : ''
      }`}
      style={origin}
    >
      <WindowBoundary key={sourceId ?? selected ?? 'directory'} onClose={onClose}>
        {sourceId ? (
          <div className="sources-modal-view" key={`source-${sourceId}`}>
            <button
              type="button"
              className="sources-modal-back"
              onClick={() => onOpenSource(undefined)}
            >
              <ArrowLeft size={15} aria-hidden="true" />
              {t('modal.backToDatabases')}
            </button>
            <SourceDetail
              projectId={projectId}
              sourceId={sourceId}
              canEdit={canEdit}
              canManage={canManage}
              onAsk={onAsk}
              onDeleted={() => onOpenSource(undefined)}
            />
          </div>
        ) : knowledge ? (
          <div className="sources-modal-view" key="knowledge">
            <p className="sources-modal-intro">{t('modal.knowledgeIntro')}</p>
            <KnowledgeView
              projectId={projectId}
              mode="graph"
              running={running}
              canEdit={canEdit}
              initial={knowledgeAt}
              initialVersion={knowledgeVersion}
              trace={knowledgeTrace}
              onOpenDocument={(id) => {
                setDocument(id);
                onSelect('documents');
              }}
            />
          </div>
        ) : chosen ? (
          <div className="sources-modal-view" key={chosen.kind}>
            <button
              type="button"
              className="sources-modal-back"
              onClick={() => onSelect(undefined)}
            >
              <ArrowLeft size={15} aria-hidden="true" />
              {t('modal.backToSources')}
            </button>
            <p className="sources-modal-intro">{chosen.caption}</p>
            {chosen.kind === 'databases' ? (
              <DatabaseView
                projectId={projectId}
                sources={sources}
                canEdit={canEdit}
                canManage={canManage}
                onConnect={onConnect}
                onOpen={onOpenSource}
              />
            ) : chosen.kind === 'definitions' ? (
              <DefinitionsView
                projectId={projectId}
                snapshot={snapshot}
                error={snapshotError}
                onRetry={onRetrySnapshot}
                canEdit={canEdit}
              />
            ) : chosen.kind === 'documents' ? (
              <DocumentsView
                projectId={projectId}
                canEdit={canEdit}
                initial={document}
                onOpenedChange={setReading}
              />
            ) : (
              <p className="sources-empty-copy">{COMING[chosen.kind] && t(COMING[chosen.kind]!)}</p>
            )}
          </div>
        ) : (
          <div className="sources-modal-view" key="directory">
            <p className="sources-modal-intro">{t('modal.directoryIntro')}</p>
            <div className="sources-directory">
              {items.map((item) => (
                <button
                  key={item.kind}
                  type="button"
                  className={`sources-category sources-category-${item.kind}`}
                  aria-label={t('modal.view', { title: item.title })}
                  onClick={() => onSelect(item.kind)}
                >
                  <span className="sources-symbol" aria-hidden="true">
                    <item.icon size={20} />
                  </span>
                  <span className="sources-category-text">
                    <strong>{item.title}</strong>
                    <span className="sources-category-caption">
                      {item.caption} ·{' '}
                      {item.value === null
                        ? t('modal.comingSoon')
                        : item.kind === 'databases' && item.value === 0
                          ? t('modal.connectToStart')
                          : t('modal.summary')}
                    </span>
                  </span>
                  <span className="sources-category-value">{displayValue(item.value)}</span>
                  <ArrowRight size={17} aria-hidden="true" />
                </button>
              ))}
            </div>
          </div>
        )}
      </WindowBoundary>
    </Dialog>
  );
}
