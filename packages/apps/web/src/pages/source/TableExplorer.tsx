import { useQuery } from '@tanstack/react-query';
import { ArrowUp, CalendarRange, Hash, KeyRound, Search, Sparkles, Tag, Type } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import { AnimatePresence, motion } from 'motion/react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { spring } from '../../components/motion';
import { locale } from '../../i18n';
import { compactKo, fullKo } from '../../lib/format';
import type {
  CodeDomain,
  ColumnKnowledge,
  KnowledgeSnapshot,
  TableKnowledge,
} from '../../lib/knowledge';
import { tableTitle } from '../../lib/knowledge';
import { laneOf } from '../../lib/knowledge-map';
import { keys } from '../../lib/query-keys';
import type { TableResult } from '../../lib/analyses';
import { sourcesApi, type Source, type Table } from '../../lib/sources';
import { useLatestAnalysis } from './AnalysisProgress';
import './explorer.css';
import { TableSampleDialog } from './TableSampleDialog';

const ROLE_ICON: Record<ColumnKnowledge['role'], LucideIcon> = {
  identifier: KeyRound,
  time: CalendarRange,
  measure: Hash,
  code: Tag,
  dimension: Tag,
  attribute: Type,
  other: Type,
};

const PERIODS = ['all', 'lastMonth', 'last7'] as const;
type Period = (typeof PERIODS)[number];

/** A table of the source: what the catalog says, and what the knowledge made of it. */
type Row = { table: Table; known?: TableKnowledge; status?: TableResult };

/**
 * A source's tables to explore and ask from. On the left each table, its rows drawn on
 * one scale beside the others, marked by what it is and whether the analysis read it; on
 * the right the table chosen: its columns by what each is, with values seen, and a
 * question put together from what it measures and what it can be broken down by, asked
 * in the conversation (through the path every question takes: its checks, its scope, its
 * budget).
 */
export function TableExplorer({
  projectId,
  source,
  snapshot,
  onAsk,
}: {
  projectId: string;
  source: Source;
  snapshot: KnowledgeSnapshot | undefined;
  /** Asks a question in the conversation; not given, the question cannot be asked here. */
  onAsk?: (question: string) => void;
}) {
  const { t } = useTranslation('sources');
  const [filter, setFilter] = useState('');
  const [picked, setPicked] = useState<string | null>(null);
  const catalogKey = source.capture?.catalog_key;
  const catalog = useQuery({
    queryKey: keys.catalog(projectId, source.id, catalogKey),
    queryFn: () => sourcesApi.catalog(projectId, source.id),
    enabled: Boolean(catalogKey),
  });
  const latest = useLatestAnalysis(projectId, source.id);
  if (!source.capture) return <p className="sources-empty-copy">{t('detail.notCaptured')}</p>;
  if (catalog.isPending) return <p className="page-status">{t('detail.loadingTables')}</p>;
  if (catalog.isError) {
    return (
      <p className="form-error" role="alert">
        {catalog.error.message}
      </p>
    );
  }
  const known = new Map(
    (snapshot?.tables ?? [])
      .filter((k) => k.source_id === source.id)
      .map((k) => [`${k.database}.${k.name}`, k]),
  );
  const status = new Map<string, TableResult>(
    (latest.data?.tables ?? []).map((r) => [`${r.database}.${r.table}`, r]),
  );
  const rows: Row[] = catalog.data.tables.map((table) => {
    const id = `${table.database}.${table.name}`;
    return { table, known: known.get(id), status: status.get(id) };
  });
  const search = filter.trim().toLocaleLowerCase(locale());
  const has = (text: string | null | undefined) =>
    Boolean(text) && text!.toLocaleLowerCase(locale()).includes(search);
  // A table is found by its own name and words, or by a column's: its name, its label in
  // the knowledge, its description; the columns that were are said under it.
  const found = rows.map((row) => {
    const { table, known } = row;
    if (!search) return { row, columns: [] as string[] };
    const own = has(table.name) || has(table.description) || has(known?.label);
    const columns = [...table.columns, ...table.partition_keys]
      .filter((c) => {
        const about = known?.columns.find((k) => k.name === c.name);
        return has(c.name) || has(c.description) || has(about?.label) || has(about?.description);
      })
      .map((c) => known?.columns.find((k) => k.name === c.name)?.label || c.name);
    return own || columns.length ? { row, columns: own ? [] : columns } : null;
  });
  const matches = found.filter((f) => f !== null);
  const shown = matches.map((f) => f.row);
  const byColumn = new Map(
    matches.map((f) => [`${f.row.table.database}.${f.row.table.name}`, f.columns]),
  );
  const most = Math.max(1, ...rows.map((r) => r.known?.rows ?? 0));
  const chosen = rows.find((r) => `${r.table.database}.${r.table.name}` === picked) ?? shown[0];
  const chosenId = chosen && `${chosen.table.database}.${chosen.table.name}`;

  return (
    <div className="explorer">
      <div className="explorer-list">
        <div className="source-search">
          <Search size={16} aria-hidden="true" />
          <input
            type="search"
            aria-label={t('explore.searchLabel')}
            placeholder={t('explore.searchPlaceholder')}
            value={filter}
            onChange={(event) => setFilter(event.target.value)}
          />
        </div>
        {shown.length === 0 ? (
          <p className="field-hint">{search ? t('detail.noMatch') : t('detail.noTables')}</p>
        ) : (
          <ul aria-label={t('explore.tables')}>
            {shown.map(({ table, known, status }, i) => {
              const id = `${table.database}.${table.name}`;
              return (
                <li key={id} style={{ ['--i' as string]: i }}>
                  <button
                    type="button"
                    aria-pressed={id === chosenId}
                    data-lane={known ? laneOf(known) : undefined}
                    onClick={() => setPicked(id)}
                  >
                    <span className="explorer-name">
                      <strong>{known ? tableTitle(known) : table.name}</strong>
                      <small>
                        <code>{table.name}</code>
                        {(byColumn.get(id) ?? []).length > 0 && (
                          <mark className="explorer-hit">
                            {t('explore.hit', {
                              columns: byColumn.get(id)!.slice(0, 3).join(', '),
                            })}
                          </mark>
                        )}
                        {status && status.status !== 'profiled' && (
                          <em data-status={status.status}>
                            {t(`detail.profile.${status.status}`)}
                          </em>
                        )}
                      </small>
                    </span>
                    <span className="explorer-rows">
                      {known?.rows != null ? compactKo(known.rows) : '—'}
                    </span>
                    {/* Its rows on the scale of the largest table here. */}
                    <span className="explorer-scale" aria-hidden="true">
                      <span
                        style={{
                          width: `${known?.rows ? Math.max(2, (Math.log10(known.rows + 1) / Math.log10(most + 1)) * 100) : 0}%`,
                        }}
                      />
                    </span>
                    {id === chosenId && (
                      <motion.span
                        layoutId="explorer-pick"
                        className="explorer-pick"
                        transition={spring.snappy}
                      />
                    )}
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </div>
      <AnimatePresence mode="wait">
        {chosen && (
          <motion.section
            key={chosenId}
            className="explorer-detail"
            aria-label={chosen.known ? tableTitle(chosen.known) : chosen.table.name}
            initial={{ opacity: 0, x: 12 }}
            animate={{ opacity: 1, x: 0 }}
            exit={{ opacity: 0, x: -8, transition: { duration: 0.12 } }}
            transition={spring.snappy}
          >
            <TableView
              projectId={projectId}
              sourceId={source.id}
              row={chosen}
              snapshot={snapshot}
              onAsk={onAsk}
            />
          </motion.section>
        )}
      </AnimatePresence>
    </div>
  );
}

function TableView({
  projectId,
  sourceId,
  row,
  snapshot,
  onAsk,
}: {
  projectId: string;
  sourceId: string;
  row: Row;
  snapshot: KnowledgeSnapshot | undefined;
  onAsk?: (question: string) => void;
}) {
  const { t } = useTranslation('sources');
  const { table, known } = row;
  const columns: { name: string; type: string; about?: ColumnKnowledge; partition: boolean }[] = [
    ...table.columns.map((c) => ({ ...c, partition: false })),
    ...table.partition_keys.map((c) => ({ ...c, partition: true })),
  ].map((c) => ({ ...c, about: known?.columns.find((k) => k.name === c.name) }));
  const latest = known ? Object.values(known.latest_partition).join(' · ') : '';
  return (
    <>
      <header className="explorer-head">
        <div>
          <h3>{known ? tableTitle(known) : table.name}</h3>
          <code>
            {table.database}.{table.name}
          </code>
        </div>
        <dl>
          {known?.rows != null && (
            <div>
              <dt>{t('explore.rows')}</dt>
              <dd>{fullKo(known.rows)}</dd>
            </div>
          )}
          {known && (
            <div>
              <dt>{t('explore.kind')}</dt>
              <dd data-lane={laneOf(known)}>{t(`explore.lane.${laneOf(known)}`)}</dd>
            </div>
          )}
          {latest && (
            <div>
              <dt>{t('explore.latest')}</dt>
              <dd>{latest}</dd>
            </div>
          )}
        </dl>
      </header>
      {!known && <p className="field-hint">{t('explore.notRead')}</p>}
      <div className="explorer-actions">
        <TableSampleDialog projectId={projectId} sourceId={sourceId} table={table} known={known} />
        {known && onAsk && <AskDialog table={known} snapshot={snapshot} onAsk={onAsk} />}
      </div>
      <h4 className="explorer-sub">{t('explore.columns', { count: columns.length })}</h4>
      <ul className="explorer-columns">
        {columns.map(({ name, type, about, partition }, i) => {
          const Icon = ROLE_ICON[about?.role ?? 'other'];
          return (
            <li key={name} data-role={about?.role} style={{ ['--i' as string]: i }}>
              <span className="explorer-role" aria-hidden="true">
                <Icon size={13} />
              </span>
              <span className="explorer-column">
                <strong>{about?.label || name}</strong>
                <small>
                  <code>{name}</code> · <code>{type}</code>
                  {partition && ` · ${t('detail.partition')}`}
                  {about && ` · ${t(`explore.role.${about.role}`)}`}
                </small>
                {about?.excludes_rows_when && (
                  <em className="explorer-rule">
                    {t('explore.excluded', { value: about.excludes_rows_when })}
                  </em>
                )}
              </span>
              {about && (
                <ColumnValues
                  column={about}
                  domain={snapshot?.code_domains?.find(
                    (d) => d.table === known?.id && d.code_column === about.name,
                  )}
                />
              )}
            </li>
          );
        })}
      </ul>
    </>
  );
}

/**
 * A question put together from the table: what to count (its metrics, or its rows), what
 * to break it down by (its codes and times), and when. The question reads as it is made,
 * can be written over, and is asked in the conversation.
 */
function AskDialog({
  table,
  snapshot,
  onAsk,
}: {
  table: TableKnowledge;
  snapshot: KnowledgeSnapshot | undefined;
  onAsk: (question: string) => void;
}) {
  const { t } = useTranslation('sources');
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button variant="secondary" aria-haspopup="dialog" onClick={() => setOpen(true)}>
        <Sparkles size={14} aria-hidden="true" />
        {t('explore.ask')}
      </Button>
      <Dialog
        open={open}
        title={t('explore.ask')}
        onClose={() => setOpen(false)}
        className="explorer-ask-dialog"
      >
        <Ask
          table={table}
          snapshot={snapshot}
          onAsk={(question) => {
            setOpen(false);
            onAsk(question);
          }}
        />
      </Dialog>
    </>
  );
}

function Ask({
  table,
  snapshot,
  onAsk,
}: {
  table: TableKnowledge;
  snapshot: KnowledgeSnapshot | undefined;
  onAsk: (question: string) => void;
}) {
  const { t } = useTranslation('sources');
  const title = tableTitle(table);
  const metrics = (snapshot?.metrics ?? []).filter(
    (m) => m.table === table.id && m.status === 'valid',
  );
  const counts = [...metrics.map((m) => m.label), t('explore.rowCount', { table: title })];
  const bys = table.columns.filter((c) => c.role === 'code' || c.role === 'dimension');
  const timed =
    table.columns.some((c) => c.role === 'time') || table.temporal_partition_keys.length;
  const [count, setCount] = useState(counts[0]);
  const [by, setBy] = useState<string | null>(null);
  const [period, setPeriod] = useState<Period>('all');
  const made = t('explore.question', {
    period: period === 'all' ? '' : `${t(`explore.period.${period}`)} `,
    by: by ? t('explore.by', { column: by }) : '',
    what: count,
  }).trim();
  const [written, setWritten] = useState<string | null>(null);
  const question = written ?? made;
  return (
    <div className="explorer-ask">
      <p className="explorer-ask-table">{title}</p>
      <div className="explorer-choice" role="group" aria-label={t('explore.what')}>
        <span>{t('explore.what')}</span>
        {counts.map((c) => (
          <button
            key={c}
            type="button"
            aria-pressed={c === count}
            onClick={() => {
              setCount(c);
              setWritten(null);
            }}
          >
            {c}
          </button>
        ))}
      </div>
      {bys.length > 0 && (
        <div className="explorer-choice" role="group" aria-label={t('explore.byWhat')}>
          <span>{t('explore.byWhat')}</span>
          {bys.slice(0, 8).map((c) => {
            const label = c.label || c.name;
            return (
              <button
                key={c.name}
                type="button"
                aria-pressed={label === by}
                onClick={() => {
                  setBy(label === by ? null : label);
                  setWritten(null);
                }}
              >
                {label}
              </button>
            );
          })}
        </div>
      )}
      {timed ? (
        <div className="explorer-choice" role="group" aria-label={t('explore.when')}>
          <span>{t('explore.when')}</span>
          {PERIODS.map((p) => (
            <button
              key={p}
              type="button"
              aria-pressed={p === period}
              onClick={() => {
                setPeriod(p);
                setWritten(null);
              }}
            >
              {t(`explore.period.${p}`)}
            </button>
          ))}
        </div>
      ) : null}
      <form
        className="explorer-question"
        onSubmit={(event) => {
          event.preventDefault();
          if (question.trim()) onAsk(question.trim());
        }}
      >
        <input
          aria-label={t('explore.questionLabel')}
          value={question}
          onChange={(event) => setWritten(event.target.value)}
        />
        <button type="submit" aria-label={t('explore.send')} disabled={!question.trim()}>
          <ArrowUp size={16} aria-hidden="true" />
        </button>
      </form>
      <p className="field-hint">{t('explore.askNote')}</p>
    </div>
  );
}

/**
 * The values a column holds, as the analysis saw them, and what each code means when the
 * knowledge has a code list for it: behind a button that says how many, in a window of
 * their own (there may be very many), found by what one types.
 */
function ColumnValues({ column, domain }: { column: ColumnKnowledge; domain?: CodeDomain }) {
  const { t } = useTranslation('sources');
  const [open, setOpen] = useState(false);
  const [find, setFind] = useState('');
  const pairs: [string, string | undefined][] = domain
    ? Object.entries(domain.values)
    : column.values.map((v) => [v, undefined]);
  if (!pairs.length) return null;
  const words = find.trim().toLocaleLowerCase(locale());
  const shown = pairs.filter(([code, label]) =>
    `${code} ${label ?? ''}`.toLocaleLowerCase(locale()).includes(words),
  );
  const name = column.label || column.name;
  return (
    <>
      <button
        type="button"
        className="explorer-values-open"
        aria-haspopup="dialog"
        aria-label={t('explore.valuesOf', { column: name, count: pairs.length })}
        onClick={() => setOpen(true)}
      >
        {t('explore.values', { count: pairs.length })}
      </button>
      <Dialog
        open={open}
        title={t('explore.valuesTitle', { column: name })}
        onClose={() => setOpen(false)}
        className="explorer-values-dialog"
      >
        <div className="explorer-values-body">
          <p className="explorer-values-about">
            <span>{domain ? t('explore.valuesDomain') : t('explore.valuesSeen')}</span>
            <strong>{t('explore.values', { count: pairs.length })}</strong>
          </p>
          {pairs.length > 12 && (
            <div className="source-search">
              <Search size={16} aria-hidden="true" />
              <input
                type="search"
                aria-label={t('explore.valuesFind')}
                placeholder={t('explore.valuesFind')}
                value={find}
                onChange={(event) => setFind(event.target.value)}
              />
            </div>
          )}
          {domain ? (
            // A code list reads as a dictionary: each code, then what it means.
            <ol
              className="explorer-codes"
              aria-label={name}
              style={{
                ['--code' as string]: `${Math.min(18, Math.max(4, ...shown.map(([c]) => c.length)))}ch`,
              }}
            >
              {shown.map(([code, label], i) => (
                <li key={code} style={{ ['--i' as string]: i }}>
                  <code>{code}</code>
                  <span className="explorer-code-line" aria-hidden="true" />
                  <span className="explorer-code-meaning">{label}</span>
                </li>
              ))}
            </ol>
          ) : (
            <ul className="explorer-seen" aria-label={name}>
              {shown.map(([code], i) => (
                <li key={code} style={{ ['--i' as string]: i }}>
                  {code}
                </li>
              ))}
            </ul>
          )}
          {shown.length === 0 && <p className="field-hint">{t('detail.noMatch')}</p>}
        </div>
      </Dialog>
    </>
  );
}
