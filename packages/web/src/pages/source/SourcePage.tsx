import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle,
  ArrowLeft,
  ChevronRight,
  Plus,
  RefreshCw,
  Search,
  Trash2,
} from 'lucide-react';
import { useState } from 'react';
import { Link, useParams } from 'react-router';
import { Button } from '../../components/Button';
import { projectsApi } from '../../lib/projects';
import type { TableResult } from '../../lib/analyses';
import { csvApi, sourceSummary, sourcesApi, type Source, type Table } from '../../lib/sources';
import { CsvUploadDialog } from '../project/CsvUploadDialog';
import { AnalysisCard, useLatestAnalysis } from './AnalysisCard';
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

export function SourcePage() {
  const { projectId = '', sourceId = '' } = useParams();
  const queryClient = useQueryClient();
  const [filter, setFilter] = useState('');
  const [adding, setAdding] = useState(false);
  const project = useQuery({
    queryKey: ['projects', projectId],
    queryFn: () => projectsApi.get(projectId),
  });
  const source = useQuery({
    queryKey: ['sources', projectId, sourceId],
    queryFn: () => sourcesApi.get(projectId, sourceId),
    refetchInterval: (query) => (query.state.data?.status === 'importing' ? 4000 : false),
  });
  const catalogKey = source.data?.capture?.catalog_key;
  const catalog = useQuery({
    queryKey: ['catalog', projectId, sourceId, catalogKey],
    queryFn: () => sourcesApi.catalog(projectId, sourceId),
    enabled: Boolean(catalogKey),
  });
  const latest = useLatestAnalysis(projectId, sourceId);
  const tableStatus = new Map(
    (latest.data?.tables ?? []).map((t) => [`${t.database}.${t.table}`, t] as const),
  );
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
  const search = filter.trim().toLocaleLowerCase('ko');
  const tables = (catalog.data?.tables ?? []).filter((t) =>
    `${t.name} ${t.description}`.toLocaleLowerCase('ko').includes(search),
  );
  const databases = catalog.data?.databases ?? (isCsv ? [] : data.config.databases);
  const canEdit = Boolean(project.data && project.data.role !== 'viewer');

  return (
    <div className="source-page">
      <Link className="source-back" to={`/projects/${encodeURIComponent(projectId)}`}>
        <ArrowLeft size={14} aria-hidden="true" />
        {project.data?.name ?? '프로젝트'}
      </Link>
      <header className="source-header">
        <div>
          <p className="source-kind">
            {isCsv ? 'CSV 파일 · Knoria 데이터 레이크' : '데이터베이스 · AWS Glue / Athena'}
          </p>
          <h1>{data.name}</h1>
          <p className="source-meta">
            {data.status === 'importing'
              ? '파일을 가져오는 중입니다.'
              : `${sourceSummary(data)} · ${
                  data.capture ? dateTime.format(new Date(data.capture.captured_at)) : ''
                }에 가져옴`}
          </p>
        </div>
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
              {recapture.isPending ? '가져오는 중' : '다시 가져오기'}
            </Button>
          ))}
      </header>

      {(recapture.isError || data.last_error) && (
        <p className="form-error source-error" role="alert">
          <AlertTriangle size={14} aria-hidden="true" />
          {recapture.isError ? recapture.error.message : data.last_error}
        </p>
      )}

      {isCsv && <CsvTables projectId={projectId} source={data} canEdit={canEdit} />}

      {data.capture && <AnalysisCard projectId={projectId} sourceId={sourceId} canEdit={canEdit} />}

      {data.capture && (
        <>
          <div className="source-toolbar">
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
          </div>
          {catalog.isPending ? (
            <p className="page-status">테이블 정보를 불러오는 중</p>
          ) : catalog.isError ? (
            <p className="form-error" role="alert">
              {catalog.error.message}
            </p>
          ) : (
            databases.map((database) => {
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
            })
          )}
        </>
      )}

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
