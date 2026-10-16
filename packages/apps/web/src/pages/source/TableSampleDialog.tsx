import { useMutation } from '@tanstack/react-query';
import { Code2, Play, RotateCcw } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { CopyButton } from '../../components/CopyButton';
import { Dialog } from '../../components/Dialog';
import { LoaderMark } from '../../components/LoaderMark';
import { LoadError } from '../../components/LoadError';
import { SqlView } from '../../components/SqlView';
import { formatBytes } from '../../lib/analyses';
import type { TableKnowledge } from '../../lib/knowledge';
import { sourcesApi, type Table } from '../../lib/sources';
import './table-sample.css';

const identifier = (value: string) => `"${value.replaceAll('"', '""')}"`;
const literal = (value: string, type: string) => {
  const quoted = `'${value.replaceAll("'", "''")}'`;
  if (/^(bigint|integer|smallint|tinyint|double|real|boolean|date|timestamp)$/i.test(type))
    return `CAST(${quoted} AS ${type.toUpperCase()})`;
  return quoted;
};

export function tableSampleSql(table: Table, known?: TableKnowledge): string {
  const filters = table.partition_keys.flatMap((column) => {
    const value = known?.latest_partition[column.name];
    return value === undefined
      ? []
      : [`${identifier(column.name)} = ${literal(value, column.type)}`];
  });
  return `SELECT *\nFROM ${identifier(table.database)}.${identifier(table.name)}${
    filters.length ? `\nWHERE ${filters.join('\n  AND ')}` : ''
  }\nLIMIT 100`;
}

export function TableSampleDialog({
  projectId,
  sourceId,
  table,
  known,
}: {
  projectId: string;
  sourceId: string;
  table: Table;
  known?: TableKnowledge;
}) {
  const { t } = useTranslation('sources');
  const [open, setOpen] = useState(false);
  const [sql, setSql] = useState(() => tableSampleSql(table, known));
  const run = useMutation({
    mutationFn: (text: string) =>
      sourcesApi.sample(projectId, sourceId, {
        database: table.database,
        table: table.name,
        sql: text,
      }),
  });
  const result = run.data;
  return (
    <>
      <Button
        variant="secondary"
        className="table-sample-open"
        aria-haspopup="dialog"
        onClick={() => setOpen(true)}
      >
        <Code2 size={14} aria-hidden="true" />
        {t('sample.open')}
      </Button>
      <Dialog
        open={open}
        title={t('sample.title', { table: known?.label || table.name })}
        onClose={() => setOpen(false)}
        className="table-sample-dialog"
      >
        <div className="table-sample-workspace">
          <p className="table-sample-hint">{t('sample.hint')}</p>
          {table.partition_keys.length > 0 &&
            table.partition_keys.some((c) => known?.latest_partition[c.name] === undefined) && (
              <p className="table-sample-hint">{t('sample.partitionHint')}</p>
            )}
          <form
            className="table-sample-editor"
            onSubmit={(event) => {
              event.preventDefault();
              if (sql.trim() && !run.isPending) run.mutate(sql);
            }}
          >
            <textarea
              aria-label={t('sample.sql')}
              value={sql}
              maxLength={20_000}
              spellCheck={false}
              disabled={run.isPending}
              onChange={(event) => setSql(event.target.value)}
              onKeyDown={(event) => {
                if (
                  (event.metaKey || event.ctrlKey) &&
                  event.key === 'Enter' &&
                  !event.nativeEvent.isComposing
                ) {
                  event.preventDefault();
                  event.currentTarget.form?.requestSubmit();
                }
              }}
            />
            <div className="table-sample-tools">
              <Button type="submit" disabled={run.isPending || !sql.trim()}>
                {run.isPending ? <LoaderMark /> : <Play size={14} aria-hidden="true" />}
                {t(run.isPending ? 'sample.running' : 'sample.run')}
              </Button>
              <Button
                variant="secondary"
                disabled={run.isPending}
                onClick={() => {
                  setSql(tableSampleSql(table, known));
                  run.reset();
                }}
              >
                <RotateCcw size={14} aria-hidden="true" />
                {t('sample.reset')}
              </Button>
              <CopyButton
                text={sql}
                said={{
                  copy: t('desk.copySql', { ns: 'project' }),
                  copied: t('desk.copied', { ns: 'project' }),
                  failed: t('desk.copyFailed', { ns: 'project' }),
                }}
              />
              <span>{t('sample.limits')}</span>
            </div>
          </form>
          <div className="table-sample-output" aria-busy={run.isPending}>
            {run.isPending ? (
              <div className="table-sample-empty" role="status">
                <LoaderMark />
                <span>{t('sample.running')}</span>
              </div>
            ) : run.isError ? (
              <LoadError error={run.error} />
            ) : result ? (
              <>
                <div className="table-sample-result-meta" role="status">
                  <strong>{t('sample.rows', { count: result.rows.length })}</strong>
                  <span>{(result.elapsed_ms / 1000).toFixed(1)}s</span>
                  <span>
                    {t('sample.scanned', {
                      bytes: result.billing_known ? formatBytes(result.scanned_bytes) : '—',
                    })}
                  </span>
                  {result.truncated && <span>{t('sample.truncated')}</span>}
                </div>
                <div className="table-sample-grid">
                  <table aria-label={t('sample.result')}>
                    <thead>
                      <tr>
                        {result.columns.map((name, i) => (
                          <th key={i}>
                            {name}
                            {result.types[i] && <small>{result.types[i]}</small>}
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {result.rows.map((row, i) => (
                        <tr key={i}>
                          {row.map((value, j) => (
                            <td key={j}>{value === null ? <em>NULL</em> : value}</td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  {!result.rows.length && <p className="table-sample-hint">{t('sample.noRows')}</p>}
                </div>
                <details className="table-sample-executed">
                  <summary>{t('sample.executed')}</summary>
                  <SqlView sql={result.sql} />
                </details>
              </>
            ) : (
              <div className="table-sample-empty">
                <Code2 size={24} />
                <p>{t('sample.beforeRun')}</p>
              </div>
            )}
          </div>
        </div>
      </Dialog>
    </>
  );
}
