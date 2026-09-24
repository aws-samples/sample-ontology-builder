import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertTriangle, ChevronRight, Plus, RefreshCw, Search, Trash2 } from 'lucide-react';
import { useState } from 'react';
import { Button } from '../../components/Button';
import type { TableResult } from '../../lib/analyses';
import { csvApi, sourceSummary, sourcesApi, type Source, type Table } from '../../lib/sources';
import { CsvUploadDialog } from '../project/CsvUploadDialog';
import { runProgress } from '../../lib/analyses';
import { AnalysisProgress, useLatestAnalysis } from './AnalysisProgress';
import { KnowledgeView, useKnowledge } from './KnowledgeView';
import './source.css';

const dateTime = new Intl.DateTimeFormat('ko', { dateStyle: 'medium', timeStyle: 'short' });

const PROFILE_LABEL: Record<TableResult['status'], string> = {
  profiled: '프로파일 완료',
  partial: '일부 컬럼',
  skipped_budget: '예산 초과',
  failed: '프로파일 실패',
};

function TableRow({ table, status }: { table: Table; status?: TableResult }) {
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
        <span className="table-row-count">컬럼 {columns.length}</span>
        {status && (
          <span className="table-row-status" data-status={status.status} title={status.error}>
            {PROFILE_LABEL[status.status]}
          </span>
        )}
      </button>
      {open && (
        <table className="column-table">
          <thead>
            <tr>
              <th>컬럼</th>
              <th>타입</th>
              <th>설명</th>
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
                  <code>{column.name}</code> <span className="partition-badge">파티션</span>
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
  const queryClient = useQueryClient();
  const remove = useMutation({
    mutationFn: (table: string) => csvApi.deleteTable(projectId, source.id, table),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ['sources', projectId] }),
  });
  return (
    <section className="csv-imports" aria-label="CSV 파일">
      <h2>파일</h2>
      <ul>
        {source.config.tables.map((table) => (
          <li key={table.table_name} data-status={table.status}>
            <span>
              <code>{table.table_name}</code>
              <small>{table.file_name}</small>
            </span>
            <span className="csv-import-status">
              {table.status === 'importing'
                ? '가져오는 중'
                : table.status === 'ready'
                  ? '가져옴'
                  : '실패'}
            </span>
            {canEdit && source.status !== 'importing' && (
              <button
                type="button"
                className="csv-remove"
                aria-label={`${table.table_name} 삭제`}
                disabled={remove.isPending}
                onClick={() => {
                  if (window.confirm(`${table.table_name} 테이블을 삭제할까요?`)) {
                    remove.mutate(table.table_name);
                  }
                }}
              >
                <Trash2 size={15} aria-hidden="true" />
              </button>
            )}
            {table.error && <p className="csv-import-error">{table.error}</p>}
          </li>
        ))}
      </ul>
      {remove.isError && (
        <p className="form-error" role="alert">
          {remove.error.message}
        </p>
      )}
    </section>
  );
}

type Tab = 'knowledge' | 'analysis' | 'tables';

function minutesSince(iso: string): string {
  const minutes = Math.floor((Date.now() - new Date(iso).getTime()) / 60000);
  return minutes < 1 ? '방금 시작' : `${minutes}분 경과`;
}

const TABS: { tab: Tab; title: string }[] = [
  { tab: 'knowledge', title: '테이블 지도' },
  { tab: 'analysis', title: '분석' },
  { tab: 'tables', title: '테이블' },
];

function Tables({ projectId, source }: { projectId: string; source: Source }) {
  const [filter, setFilter] = useState('');
  const catalogKey = source.capture?.catalog_key;
  const catalog = useQuery({
    queryKey: ['catalog', projectId, source.id, catalogKey],
    queryFn: () => sourcesApi.catalog(projectId, source.id),
    enabled: Boolean(catalogKey),
  });
  const latest = useLatestAnalysis(projectId, source.id);
  const tableStatus = new Map(
    (latest.data?.tables ?? []).map((t) => [`${t.database}.${t.table}`, t] as const),
  );
  if (!source.capture)
    return <p className="sources-empty-copy">테이블을 아직 가져오지 않았습니다.</p>;
  if (catalog.isPending) return <p className="page-status">테이블 정보를 불러오는 중</p>;
  if (catalog.isError) {
    return (
      <p className="form-error" role="alert">
        {catalog.error.message}
      </p>
    );
  }
  const search = filter.trim().toLocaleLowerCase('ko');
  const tables = catalog.data.tables.filter((t) =>
    `${t.name} ${t.description}`.toLocaleLowerCase('ko').includes(search),
  );
  return (
    <div className="source-tables">
      <div className="source-search">
        <Search size={16} aria-hidden="true" />
        <input
          type="search"
          aria-label="테이블 검색"
          placeholder="테이블 이름 또는 설명으로 검색"
          value={filter}
          onChange={(event) => setFilter(event.target.value)}
        />
      </div>
      {catalog.data.databases.map((database) => {
        const inDatabase = tables.filter((t) => t.database === database);
        return (
          <section key={database} className="database-group" aria-label={database}>
            <h2>
              {database} <span>{inDatabase.length}</span>
            </h2>
            {inDatabase.length === 0 ? (
              <p className="field-hint">
                {search ? '일치하는 테이블이 없습니다.' : '테이블이 없습니다.'}
              </p>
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
  const queryClient = useQueryClient();
  const knowledge = useKnowledge(projectId);
  const latest = useLatestAnalysis(projectId, sourceId).data;
  const running = latest?.status === 'running' ? latest : undefined;
  const [chosen, setChosen] = useState<Tab | null>(null);
  const [adding, setAdding] = useState(false);
  const source = useQuery({
    queryKey: ['sources', projectId, sourceId],
    queryFn: () => sourcesApi.get(projectId, sourceId),
    refetchInterval: (query) => (query.state.data?.status === 'importing' ? 4000 : false),
  });
  const recapture = useMutation({
    mutationFn: () => sourcesApi.recapture(projectId, sourceId),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ['sources', projectId] }),
  });

  if (source.isPending) return <p className="page-status">불러오는 중</p>;
  if (source.isError) {
    return (
      <p className="page-status" role="alert">
        {source.error.message}
      </p>
    );
  }
  const data = source.data;
  const isCsv = data.kind === 'csv_upload';
  const known = knowledge.data?.snapshot.tables.some((t) => t.source_id === sourceId);
  const tab = chosen ?? (known ? 'knowledge' : 'analysis');

  return (
    <div className="source-detail">
      <header className="source-header">
        <div className="source-tabs" role="tablist" aria-label="소스 보기">
          {TABS.map(({ tab: value, title }) => (
            <button
              key={value}
              type="button"
              role="tab"
              aria-selected={tab === value}
              onClick={() => setChosen(value)}
            >
              {title}
              {value === 'analysis' && running && (
                <span className="activity-dot" aria-label="분석 중" />
              )}
            </button>
          ))}
        </div>
        <p className="source-meta">
          {isCsv ? 'CSV 파일' : 'AWS Glue / Athena'} ·{' '}
          {data.status === 'importing'
            ? '파일을 가져오는 중입니다.'
            : `${sourceSummary(data)} · ${
                data.capture ? dateTime.format(new Date(data.capture.captured_at)) : ''
              }에 가져옴`}
        </p>
        {canEdit &&
          (isCsv ? (
            <Button
              variant="secondary"
              onClick={() => setAdding(true)}
              disabled={data.status === 'importing'}
            >
              <Plus size={15} aria-hidden="true" />
              파일 추가
            </Button>
          ) : (
            <Button
              variant="secondary"
              onClick={() => recapture.mutate()}
              disabled={recapture.isPending}
            >
              <RefreshCw size={15} aria-hidden="true" />
              {recapture.isPending ? '가져오는 중' : '테이블 다시 가져오기'}
            </Button>
          ))}
      </header>

      {(recapture.isError || data.last_error) && (
        <p className="form-error source-error" role="alert">
          <AlertTriangle size={14} aria-hidden="true" />
          {recapture.isError ? recapture.error.message : data.last_error}
        </p>
      )}

      {running && tab !== 'analysis' && (
        <button type="button" className="analysis-banner" onClick={() => setChosen('analysis')}>
          <span className="activity-dot" aria-hidden="true" />
          <strong>새 분석이 진행 중입니다 · {runProgress(running)}</strong>
          <span>
            {minutesSince(running.started_at)} · 끝나면 테이블 지도가 새 버전으로 바뀝니다. 진행
            보기
          </span>
        </button>
      )}

      <div role="tabpanel" className="source-tab-panel">
        {tab === 'knowledge' && (
          <KnowledgeView projectId={projectId} sourceId={sourceId} canEdit={canEdit} />
        )}
        {tab === 'analysis' && (
          <>
            {isCsv && <CsvTables projectId={projectId} source={data} canEdit={canEdit} />}
            {data.capture && (
              <AnalysisProgress projectId={projectId} sourceId={sourceId} canEdit={canEdit} />
            )}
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
