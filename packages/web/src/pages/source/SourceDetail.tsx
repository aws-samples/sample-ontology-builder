import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertTriangle, ChevronRight, Plus, RefreshCw, Search, Trash2 } from 'lucide-react';
import { useState, useId } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import i18n, { locale } from '../../i18n';
import type { TableResult } from '../../lib/analyses';
import {
  connectionOf,
  csvApi,
  sourceSummary,
  sourcesApi,
  type Source,
  type Table,
} from '../../lib/sources';
import { CsvUploadDialog } from '../project/CsvUploadDialog';
import { runProgress } from '../../lib/analyses';
import { AnalysisProgress, useLatestAnalysis } from './AnalysisProgress';
import { KnowledgeView, useKnowledge } from './KnowledgeView';
import './source.css';
import { jobError } from '../../lib/jobs';
import { keys } from '../../lib/query-keys';
import { panelId, TabList, tabId } from '../../components/Tabs';

const dateTime = (value: Date) =>
  new Intl.DateTimeFormat(locale(), { dateStyle: 'medium', timeStyle: 'short' }).format(value);

const profileLabel = (status: TableResult['status']) => i18n.t(`sources:detail.profile.${status}`);

function TableRow({ table, status }: { table: Table; status?: TableResult }) {
  const { t } = useTranslation('sources');
  const [open, setOpen] = useState(false);
  const columns = [...table.columns, ...table.partition_keys];
  return (
    <li className="table-row">
      <button
        type="button"
        className="table-row-summary"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
      >
        <ChevronRight size={15} aria-hidden="true" />
        <code>{table.name}</code>
        <span className="table-row-description">{table.description}</span>
        <span className="table-row-count">
          {t('detail.columnCount', { count: columns.length })}
        </span>
        {status && (
          <span className="table-row-status" data-status={status.status} title={status.error}>
            {profileLabel(status.status)}
          </span>
        )}
      </button>
      {open && (
        <table className="column-table">
          <thead>
            <tr>
              <th>{t('detail.column')}</th>
              <th>{t('detail.type')}</th>
              <th>{t('detail.description')}</th>
            </tr>
          </thead>
          <tbody>
            {table.columns.map((column) => (
              <tr key={column.name}>
                <td>
                  <code>{column.name}</code>
                </td>
                <td>
                  <code>{column.type}</code>
                </td>
                <td>{column.description}</td>
              </tr>
            ))}
            {table.partition_keys.map((column) => (
              <tr key={column.name}>
                <td>
                  <code>{column.name}</code>{' '}
                  <span className="partition-badge">{t('detail.partition')}</span>
                </td>
                <td>
                  <code>{column.type}</code>
                </td>
                <td>{column.description}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </li>
  );
}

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
  return (
    <details className="csv-imports" open={failed > 0}>
      <summary className="csv-imports-head">
        <h2>
          {t('detail.files')} <span>{source.config.tables.length}</span>
        </h2>
        {canEdit && failed > 0 && source.status !== 'importing' && (
          <Button variant="secondary" disabled={retry.isPending} onClick={() => retry.mutate()}>
            <RefreshCw size={15} aria-hidden="true" />
            {t('detail.retryFailed', { count: failed })}
          </Button>
        )}
      </summary>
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
    </details>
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

function Tables({ projectId, source }: { projectId: string; source: Source }) {
  const { t } = useTranslation('sources');
  const [filter, setFilter] = useState('');
  const catalogKey = source.capture?.catalog_key;
  const catalog = useQuery({
    queryKey: keys.catalog(projectId, source.id, catalogKey),
    queryFn: () => sourcesApi.catalog(projectId, source.id),
    enabled: Boolean(catalogKey),
  });
  const latest = useLatestAnalysis(projectId, source.id);
  const tableStatus = new Map(
    (latest.data?.tables ?? []).map((r) => [`${r.database}.${r.table}`, r] as const),
  );
  if (!source.capture) return <p className="sources-empty-copy">{t('detail.notCaptured')}</p>;
  if (catalog.isPending) return <p className="page-status">{t('detail.loadingTables')}</p>;
  if (catalog.isError) {
    return (
      <p className="form-error" role="alert">
        {catalog.error.message}
      </p>
    );
  }
  const search = filter.trim().toLocaleLowerCase(locale());
  const tables = catalog.data.tables.filter((table) =>
    `${table.name} ${table.description}`.toLocaleLowerCase(locale()).includes(search),
  );
  return (
    <div className="source-tables">
      <div className="source-search">
        <Search size={16} aria-hidden="true" />
        <input
          type="search"
          aria-label={t('detail.searchLabel')}
          placeholder={t('detail.searchPlaceholder')}
          value={filter}
          onChange={(event) => setFilter(event.target.value)}
        />
      </div>
      {catalog.data.databases.map((database) => {
        const inDatabase = tables.filter((table) => table.database === database);
        return (
          <section key={database} className="database-group" aria-label={database}>
            <h2>
              {database} <span>{inDatabase.length}</span>
            </h2>
            {inDatabase.length === 0 ? (
              <p className="field-hint">{search ? t('detail.noMatch') : t('detail.noTables')}</p>
            ) : (
              <ul className="table-list">
                {inDatabase.map((table) => (
                  <TableRow
                    key={table.name}
                    table={table}
                    status={tableStatus.get(`${table.database}.${table.name}`)}
                  />
                ))}
              </ul>
            )}
          </section>
        );
      })}
    </div>
  );
}

/** One source, inside the sources window: what was learned, how, and from which tables. */
export function SourceDetail({
  projectId,
  sourceId,
  canEdit,
}: {
  projectId: string;
  sourceId: string;
  canEdit: boolean;
}) {
  const { t } = useTranslation(['sources', 'common']);
  const tabsId = useId();
  const queryClient = useQueryClient();
  const knowledge = useKnowledge(projectId);
  const latest = useLatestAnalysis(projectId, sourceId).data;
  const running = latest?.status === 'running' ? latest : undefined;
  const [chosen, setChosen] = useState<Tab | null>(null);
  const [adding, setAdding] = useState(false);
  const source = useQuery({
    queryKey: keys.source(projectId, sourceId),
    queryFn: () => sourcesApi.get(projectId, sourceId),
    refetchInterval: (query) => (query.state.data?.status === 'importing' ? 4000 : false),
  });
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
        {canEdit &&
          (isCsv ? (
            <Button
              variant="secondary"
              onClick={() => setAdding(true)}
              disabled={data.status === 'importing'}
            >
              <Plus size={15} aria-hidden="true" />
              {t('detail.addFile')}
            </Button>
          ) : (
            <Button
              variant="secondary"
              onClick={() => recapture.mutate()}
              disabled={recapture.isPending}
            >
              <RefreshCw size={15} aria-hidden="true" />
              {recapture.isPending ? t('detail.importing') : t('detail.recapture')}
            </Button>
          ))}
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
        id={panelId(tabsId, tab)}
        aria-labelledby={tabId(tabsId, tab)}
      >
        {tab === 'knowledge' && (
          <KnowledgeView projectId={projectId} sourceId={sourceId} canEdit={canEdit} />
        )}
        {tab === 'analysis' && (
          <>
            <AnalysisProgress
              projectId={projectId}
              sourceId={sourceId}
              canEdit={canEdit}
              source={data}
            />
            {isCsv && <CsvTables projectId={projectId} source={data} canEdit={canEdit} />}
          </>
        )}
        {tab === 'tables' && <Tables projectId={projectId} source={data} />}
      </div>

      {isCsv && (
        <CsvUploadDialog
          projectId={projectId}
          source={data}
          open={adding}
          onClose={() => setAdding(false)}
        />
      )}
    </div>
  );
}
