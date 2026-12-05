import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertTriangle, Files, Plus, RefreshCw, RotateCcw, Trash2 } from 'lucide-react';
import { useState, useId } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import i18n, { locale } from '../../i18n';
import {
  connectionOf,
  csvApi,
  fileUploadsEnabled,
  sourceSummary,
  sourcesApi,
  type Source,
} from '../../lib/sources';
import { CsvUploadDialog } from '../project/CsvUploadDialog';
import { FileUploadDialog } from '../project/FileUploadDialog';
import { CsvReimportDialog } from './CsvReimportDialog';
import { FileImports } from './FileImports';
import { runProgress } from '../../lib/analyses';
import { AnalysisProgress, useLatestAnalysis } from './AnalysisProgress';
import { KnowledgeView, useKnowledge } from './KnowledgeView';
import { SourceSettingsButton, SourceSettingsDialog } from './SourceSettingsDialog';
import './source.css';
import { TableExplorer } from './TableExplorer';
import { jobError } from '../../lib/jobs';
import { keys } from '../../lib/query-keys';
import { liveInterval } from '../../lib/realtime';
import { useRealtimeQuery } from '../../lib/useRealtime';
import { panelId, TabList, tabId } from '../../components/Tabs';
import { SourceContextPanel } from './SourceContextPanel';

const dateTime = (value: Date) =>
  new Intl.DateTimeFormat(locale(), { dateStyle: 'medium', timeStyle: 'short' }).format(value);

function CsvTables({
  projectId,
  source,
  canEdit,
}: {
  projectId: string;
  source: Extract<Source, { kind: 'csv_upload' }>;
  canEdit: boolean;
}) {
  const { t } = useTranslation('sources');
  const queryClient = useQueryClient();
  const remove = useMutation({
    mutationFn: (table: string) => csvApi.deleteTable(projectId, source.id, table),
    onSettled: () => queryClient.invalidateQueries({ queryKey: keys.sources(projectId) }),
  });
  const retry = useMutation({
    mutationFn: () => csvApi.retryTables(projectId, source.id),
    onSettled: () => queryClient.invalidateQueries({ queryKey: keys.sources(projectId) }),
  });
  const failed = source.config.tables.filter((table) => table.status === 'failed').length;
  const [reimporting, setReimporting] = useState(false);
  return (
    <section className="csv-imports">
      <header className="csv-imports-head">
        <h2>
          {t('detail.files')} <span>{source.config.tables.length}</span>
        </h2>
        {canEdit && (
          <span className="csv-imports-actions">
            {failed > 0 && source.status !== 'importing' && (
              <Button variant="secondary" disabled={retry.isPending} onClick={() => retry.mutate()}>
                <RefreshCw size={15} aria-hidden="true" />
                {t('detail.retryFailed', { count: failed })}
              </Button>
            )}
            <Button
              variant="secondary"
              aria-haspopup="dialog"
              disabled={source.status === 'importing' && !reimporting}
              onClick={() => setReimporting(true)}
            >
              <RotateCcw size={15} aria-hidden="true" />
              {t('reimport.open')}
            </Button>
          </span>
        )}
      </header>
      <ul>
        {source.config.tables.map((table) => (
          <li key={table.table_name} data-status={table.status}>
            <span>
              <code>{table.table_name}</code>
              <small>{table.file_name}</small>
            </span>
            <span className="csv-import-status">
              {table.status === 'importing'
                ? t('detail.importing')
                : table.status === 'ready'
                  ? t('detail.imported')
                  : t('detail.importFailed')}
            </span>
            {canEdit && source.status !== 'importing' && (
              <button
                type="button"
                className="csv-remove"
                aria-label={t('detail.removeTable', { table: table.table_name })}
                disabled={remove.isPending}
                onClick={() => {
                  if (window.confirm(t('detail.confirmRemove', { table: table.table_name }))) {
                    remove.mutate(table.table_name);
                  }
                }}
              >
                <Trash2 size={15} aria-hidden="true" />
              </button>
            )}
            {table.error && <p className="csv-import-error">{jobError(table.error)}</p>}
          </li>
        ))}
      </ul>
      {retry.isError && (
        <p className="form-error" role="alert">
          {retry.error.message}
        </p>
      )}
      {remove.isError && (
        <p className="form-error" role="alert">
          {remove.error.message}
        </p>
      )}
      {canEdit && (
        <CsvReimportDialog
          projectId={projectId}
          source={source}
          open={reimporting}
          onClose={() => setReimporting(false)}
        />
      )}
    </section>
  );
}

type Tab = 'knowledge' | 'analysis' | 'tables';

function minutesSince(iso: string): string {
  const minutes = Math.floor((Date.now() - new Date(iso).getTime()) / 60000);
  return minutes < 1
    ? i18n.t('sources:detail.justStarted')
    : i18n.t('sources:detail.minutesElapsed', { count: minutes });
}

const TABS: Tab[] = ['knowledge', 'analysis', 'tables'];

/** The source, read again when its record changes (an import's files as they land). */
export function useSourceRecord(projectId: string, sourceId: string) {
  const live = useRealtimeQuery(projectId, 'source', keys.source(projectId, sourceId), sourceId);
  return useQuery({
    queryKey: keys.source(projectId, sourceId),
    queryFn: () => sourcesApi.get(projectId, sourceId),
    refetchInterval: (query) => {
      const importing = query.state.data?.status === 'importing';
      // The source is read with a viewer's access, its changes only with all of the
      // data's: refused those, its import is still looked at as before.
      return liveInterval(live === 'denied' ? 'off' : live, importing, importing ? 4000 : false);
    },
  });
}

/** One source, inside the sources window: what was learned, how, and from which tables. */
export function SourceDetail({
  projectId,
  sourceId,
  canEdit,
  canManage = false,
  onAsk,
  onDeleted,
}: {
  projectId: string;
  sourceId: string;
  canEdit: boolean;
  /** The project's owners change the source's settings (what an analysis may scan). */
  canManage?: boolean;
  /** Asks a question in the project's conversation (from the tables explored here). */
  onAsk?: (question: string) => void;
  /** After its owner deleted the source: back to the sources. */
  onDeleted?: () => void;
}) {
  const { t } = useTranslation(['sources', 'common']);
  const tabsId = useId();
  const queryClient = useQueryClient();
  const knowledge = useKnowledge(projectId);
  const latest = useLatestAnalysis(projectId, sourceId).data;
  const running = latest?.status === 'running' ? latest : undefined;
  const [chosen, setChosen] = useState<Tab | null>(null);
  // The table shown in the tables tab, held here so the analysis's list can open one there.
  const [table, setTable] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [managingFiles, setManagingFiles] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const source = useSourceRecord(projectId, sourceId);
  const recapture = useMutation({
    mutationFn: () => sourcesApi.recapture(projectId, sourceId),
    onSettled: () => queryClient.invalidateQueries({ queryKey: keys.sources(projectId) }),
  });

  if (source.isPending) return <p className="page-status">{t('common:loading')}</p>;
  if (source.isError) {
    return (
      <p className="page-status" role="alert">
        {source.error.message}
      </p>
    );
  }
  const data = source.data;
  const isCsv = data.kind === 'csv_upload';
  const isFile = isCsv || data.kind === 'file_upload';
  const UploadDialog =
    fileUploadsEnabled() || data.kind === 'file_upload' ? FileUploadDialog : CsvUploadDialog;
  const known = knowledge.data?.snapshot.tables.some((table) => table.source_id === sourceId);
  const tab = chosen ?? (known ? 'knowledge' : 'analysis');

  return (
    <div className="source-detail">
      <header className="source-header">
        <TabList
          className="source-tabs"
          label={t('detail.tabs')}
          idBase={tabsId}
          tabs={TABS}
          value={tab}
          onChange={setChosen}
          render={(value) => (
            <>
              {t(`detail.tab.${value}`)}
              {value === 'analysis' && running && (
                <span className="activity-dot" aria-label={t('analysis.running')} />
              )}
            </>
          )}
        />
        <p className="source-meta">
          {t(`connect.method.${connectionOf(data)}.title`)} ·{' '}
          {data.status === 'importing'
            ? t('detail.importingFiles')
            : t('detail.capturedAt', {
                summary: sourceSummary(data),
                when: data.capture ? dateTime(new Date(data.capture.captured_at)) : '',
              })}
        </p>
        {isFile && (
          <Button variant="secondary" onClick={() => setManagingFiles(true)}>
            <Files size={15} aria-hidden="true" />
            {t('detail.manageFiles')}
          </Button>
        )}
        {canEdit && isFile && (isCsv || fileUploadsEnabled()) && (
          <Button
            variant="secondary"
            onClick={() => setAdding(true)}
            disabled={data.status === 'importing'}
          >
            <Plus size={15} aria-hidden="true" />
            {t('detail.addFile')}
          </Button>
        )}
        {/* A copy is made once; only a connected warehouse is captured again (the API's recapture). */}
        {canEdit && data.kind === 'athena_glue' && (
          <Button
            variant="secondary"
            onClick={() => recapture.mutate()}
            disabled={recapture.isPending}
          >
            <RefreshCw size={15} aria-hidden="true" />
            {recapture.isPending ? t('detail.importing') : t('detail.recapture')}
          </Button>
        )}
        <SourceSettingsButton label={t('settings.open')} onClick={() => setSettingsOpen(true)} />
      </header>

      {(recapture.isError || data.last_error) && (
        <p className="form-error source-error" role="alert">
          <AlertTriangle size={14} aria-hidden="true" />
          {recapture.isError ? recapture.error.message : jobError(data.last_error)}
        </p>
      )}

      {running && tab !== 'analysis' && (
        <button type="button" className="analysis-banner" onClick={() => setChosen('analysis')}>
          <span className="activity-dot" aria-hidden="true" />
          <strong>{t('detail.bannerTitle', { progress: runProgress(running) })}</strong>
          <span>{t('detail.bannerBody', { elapsed: minutesSince(running.started_at) })}</span>
        </button>
      )}

      <div
        role="tabpanel"
        className="source-tab-panel"
        data-tab={tab}
        id={panelId(tabsId, tab)}
        aria-labelledby={tabId(tabsId, tab)}
      >
        {tab === 'knowledge' && (
          <KnowledgeView
            projectId={projectId}
            sourceId={sourceId}
            canEdit={canEdit}
            running={running}
          />
        )}
        {tab === 'analysis' && (
          <SourceContextPanel
            key={`${projectId}:${sourceId}`}
            projectId={projectId}
            sourceId={sourceId}
            canEdit={canEdit}
          >
            {(preparation) => (
              <AnalysisProgress
                projectId={projectId}
                sourceId={sourceId}
                canEdit={canEdit}
                source={data}
                budget={data.analysis_budget}
                preparation={preparation}
                onOpenTable={(id) => {
                  setTable(id);
                  setChosen('tables');
                }}
              />
            )}
          </SourceContextPanel>
        )}
        {tab === 'tables' && (
          <TableExplorer
            projectId={projectId}
            source={data}
            snapshot={knowledge.data?.snapshot}
            onAsk={onAsk}
            picked={table}
            onPick={setTable}
          />
        )}
      </div>

      <SourceSettingsDialog
        projectId={projectId}
        source={data}
        open={settingsOpen}
        onClose={() => setSettingsOpen(false)}
        canEdit={canEdit}
        canManage={canManage}
        onDeleted={onDeleted}
      />

      {isFile && (
        <Dialog
          open={managingFiles}
          title={t('detail.manageFiles')}
          onClose={() => setManagingFiles(false)}
          wide
          className="file-management-dialog"
        >
          <div className="file-management-content">
            {data.kind === 'csv_upload' && (
              <CsvTables projectId={projectId} source={data} canEdit={canEdit} />
            )}
            {data.kind === 'file_upload' && (
              <FileImports projectId={projectId} source={data} canEdit={canEdit} />
            )}
          </div>
        </Dialog>
      )}
      {isFile && (
        <UploadDialog
          projectId={projectId}
          source={data}
          open={adding}
          onClose={() => setAdding(false)}
        />
      )}
    </div>
  );
}
