import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertTriangle, ArrowLeft, ChevronRight, RefreshCw, Search } from 'lucide-react';
import { useState } from 'react';
import { Link, useParams } from 'react-router';
import { Button } from '../../components/Button';
import { projectsApi } from '../../lib/projects';
import { sourcesApi, type Table } from '../../lib/sources';
import './source.css';

const dateTime = new Intl.DateTimeFormat('ko', { dateStyle: 'medium', timeStyle: 'short' });

function TableRow({ table }: { table: Table }) {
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

export function SourcePage() {
  const { projectId = '', sourceId = '' } = useParams();
  const queryClient = useQueryClient();
  const [filter, setFilter] = useState('');
  const project = useQuery({
    queryKey: ['projects', projectId],
    queryFn: () => projectsApi.get(projectId),
  });
  const source = useQuery({
    queryKey: ['sources', projectId, sourceId],
    queryFn: () => sourcesApi.get(projectId, sourceId),
  });
  const catalog = useQuery({
    queryKey: ['catalog', projectId, sourceId, source.data?.capture.catalog_key],
    queryFn: () => sourcesApi.catalog(projectId, sourceId),
    enabled: source.isSuccess,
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

  const search = filter.trim().toLocaleLowerCase('ko');
  const tables = (catalog.data?.tables ?? []).filter((t) =>
    `${t.name} ${t.description}`.toLocaleLowerCase('ko').includes(search),
  );
  const databases = source.data.config.databases;
  const canEdit = project.data && project.data.role !== 'viewer';

  return (
    <div className="source-page">
      <Link className="source-back" to={`/projects/${encodeURIComponent(projectId)}`}>
        <ArrowLeft size={14} aria-hidden="true" />
        {project.data?.name ?? '프로젝트'}
      </Link>
      <header className="source-header">
        <div>
          <p className="source-kind">데이터베이스 · AWS Glue / Athena</p>
          <h1>{source.data.name}</h1>
          <p className="source-meta">
            {databases.join(' · ')} · 테이블 {source.data.capture.table_count}개 ·{' '}
            {dateTime.format(new Date(source.data.capture.captured_at))}에 가져옴
          </p>
        </div>
        {canEdit && (
          <Button
            variant="secondary"
            onClick={() => recapture.mutate()}
            disabled={recapture.isPending}
          >
            <RefreshCw size={15} aria-hidden="true" />
            {recapture.isPending ? '가져오는 중' : '다시 가져오기'}
          </Button>
        )}
      </header>

      {(recapture.isError || source.data.last_error) && (
        <p className="form-error source-error" role="alert">
          <AlertTriangle size={14} aria-hidden="true" />
          {recapture.isError ? recapture.error.message : source.data.last_error} 이전에 가져온
          정보를 계속 사용합니다.
        </p>
      )}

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
                    <TableRow key={table.name} table={table} />
                  ))}
                </ul>
              )}
            </section>
          );
        })
      )}
    </div>
  );
}
