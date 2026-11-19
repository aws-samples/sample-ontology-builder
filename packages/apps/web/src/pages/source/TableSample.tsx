import { useMutation } from '@tanstack/react-query';
import { ChevronRight, Code2, Play, RotateCcw } from 'lucide-react';
import { useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { CopyButton } from '../../components/CopyButton';
import { LoaderMark } from '../../components/LoaderMark';
import { LoadError } from '../../components/LoadError';
import { SqlView } from '../../components/SqlView';
import { useScrollEdges } from '../../components/useScrollEdges';
import { formatBytes } from '../../lib/analyses';
import type { TableKnowledge } from '../../lib/knowledge';
import { sourcesApi, type Table, type TableSample as Sample } from '../../lib/sources';
import '../project/result-table.css';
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

/**
 * A table's sample: its SQL, to run as it is or written over, and its rows. Kept by the
 * table shown, not by its tab, so a sample run stays while its columns are looked at.
 */
export function useTableSample(
  projectId: string,
  sourceId: string,
  table: Table,
  known?: TableKnowledge,
) {
  const [sql, setSql] = useState(() => tableSampleSql(table, known));
  const run = useMutation({
    mutationFn: (text: string) =>
      sourcesApi.sample(projectId, sourceId, {
        database: table.database,
        table: table.name,
        sql: text,
      }),
  });
  return {
    table,
    known,
    sql,
    setSql,
    run,
    reset: () => {
      setSql(tableSampleSql(table, known));
      run.reset();
    },
  };
}

export type TableSampleState = ReturnType<typeof useTableSample>;

/** The sample in place: run only when asked (it reads the warehouse), its rows below. */
export function TableSample({ sample }: { sample: TableSampleState }) {
  const { t } = useTranslation('sources');
  const { table, known, sql, setSql, run, reset } = sample;
  const result = run.data;
  const submit = () => {
    if (sql.trim() && !run.isPending) run.mutate(sql);
  };
  return (
    <div className="table-sample">
      <form
        className="table-sample-editor"
        onSubmit={(event) => {
          event.preventDefault();
          submit();
        }}
      >
        <div className="table-sample-tools">
          <Button type="submit" disabled={run.isPending || !sql.trim()}>
            {run.isPending ? <LoaderMark /> : <Play size={14} aria-hidden="true" />}
            {t(run.isPending ? 'sample.running' : 'sample.run')}
          </Button>
          <Button variant="secondary" disabled={run.isPending} onClick={reset}>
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
        <p className="table-sample-hint">
          {t('sample.hint')}
          {table.partition_keys.some((c) => known?.latest_partition[c.name] === undefined) &&
            ` ${t('sample.partitionHint')}`}
        </p>
        {/* The SQL folded to one line, opened to read it whole or write over it. */}
        <details className="table-sample-sql">
          <summary>
            <ChevronRight size={14} aria-hidden="true" />
            <span>{t('sample.sqlSummary')}</span>
            <code>{sql.replace(/\s+/g, ' ')}</code>
          </summary>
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
        </details>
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
            {result.rows.length ? (
              <SampleRows result={result} />
            ) : (
              <p className="table-sample-hint">{t('sample.noRows')}</p>
            )}
            <details className="table-sample-executed">
              <summary>{t('sample.executed')}</summary>
              <SqlView sql={result.sql} />
            </details>
          </>
        ) : (
          <div className="table-sample-empty">
            <Code2 size={22} aria-hidden="true" />
            <p>{t('sample.beforeRun')}</p>
          </div>
        )}
      </div>
    </div>
  );
}

/**
 * The rows a sample read, in an answer's table: reachable by Tab and scrolled by the arrow
 * keys, its head held, the edge with more beyond it faded.
 */
function SampleRows({ result }: { result: Sample }) {
  const { t } = useTranslation('sources');
  const frame = useRef<HTMLDivElement>(null);
  const more = useScrollEdges(frame);
  return (
    <div
      ref={frame}
      className="result-scroll table-sample-scroll"
      tabIndex={0}
      role="region"
      aria-label={t('sample.resultFrame')}
      data-more-left={more.left || undefined}
      data-more-right={more.right || undefined}
    >
      <table className="result-table" aria-label={t('sample.result')}>
        <thead>
          <tr>
            {result.columns.map((name, i) => (
              <th key={i}>
                <span>
                  {name}
                  {result.types[i] && <small>{result.types[i]}</small>}
                </span>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {result.rows.map((row, i) => (
            <tr key={i} style={{ ['--r' as string]: Math.min(i, 16) }}>
              {row.map((value, j) => (
                <td key={j} title={value && value.length > 48 ? value : undefined}>
                  {value === null ? <em>NULL</em> : value}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
