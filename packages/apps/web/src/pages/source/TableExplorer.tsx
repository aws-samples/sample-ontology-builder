import { useQuery } from '@tanstack/react-query';
import { ArrowUp, Search, Sparkles } from 'lucide-react';
import { AnimatePresence, motion } from 'motion/react';
import { useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { spring } from '../../components/motion';
import { panelId, TabList, tabId } from '../../components/Tabs';
import { locale } from '../../i18n';
import { compactKo, fullKo } from '../../lib/format';
import type { KnowledgeSnapshot, TableKnowledge } from '../../lib/knowledge';
import { formWords, shownLabel, tableOwnTitle, tableTitle } from '../../lib/knowledge';
import { laneOf } from '../../lib/knowledge-map';
import { keys } from '../../lib/query-keys';
import type { TableResult } from '../../lib/analyses';
import { sourcesApi, type Source, type Table } from '../../lib/sources';
import { useLatestAnalysis } from './AnalysisProgress';
import './explorer.css';
import { TableColumns, tableColumns } from './TableColumns';
import { TableJoins, TableMetrics } from './TableJoinsMetrics';
import { TableSample, useTableSample } from './TableSample';

/** What a table shows, a tab each; joins and metrics only where the knowledge read it. */
const VIEWS = ['columns', 'sample', 'joins', 'metrics'] as const;
type View = (typeof VIEWS)[number];

const PERIODS = ['all', 'lastMonth', 'last7'] as const;
type Period = (typeof PERIODS)[number];

/** A table of the source: what the catalog says, and what the knowledge made of it. */
type Row = { table: Table; known?: TableKnowledge; status?: TableResult };

/**
 * A source's tables to explore and ask from. On the left each table, its rows drawn on
 * one scale beside the others, marked by what it is and whether the analysis read it; on
 * the right the table chosen, in tabs: its columns grouped by what each is, with values
 * seen; a sample of its rows run in place; the tables it joins and the metrics defined on
 * it; and a question put together from what it measures and what it can be broken down
 * by, asked in the conversation (through the path every question takes: its checks, its
 * scope, its budget).
 *
 * `picked` / `onPick`: the table chosen (`database.table`), held by whoever opens a table
 * here from elsewhere (the analysis's list of tables); not given, it is held here.
 */
export function TableExplorer({
  projectId,
  source,
  snapshot,
  onAsk,
  picked: held,
  onPick,
}: {
  projectId: string;
  source: Source;
  snapshot: KnowledgeSnapshot | undefined;
  /** Asks a question in the conversation; not given, the question cannot be asked here. */
  onAsk?: (question: string) => void;
  picked?: string | null;
  onPick?: (id: string) => void;
}) {
  const { t } = useTranslation('sources');
  const [filter, setFilter] = useState('');
  const [pickedHere, setPickedHere] = useState<string | null>(null);
  const picked = held !== undefined ? held : pickedHere;
  const setPicked = onPick ?? setPickedHere;
  const [view, setView] = useState<View>('columns');
  const list = useRef<HTMLUListElement>(null);
  const catalogKey = source.capture?.catalog_key;
  const catalog = useQuery({
    queryKey: keys.catalog(projectId, source.id, catalogKey),
    queryFn: () => sourcesApi.catalog(projectId, source.id),
    enabled: Boolean(catalogKey),
  });
  const latest = useLatestAnalysis(projectId, source.id);
  // A table opened from elsewhere is brought into view in the list (the list may be long).
  useEffect(() => {
    list.current
      ?.querySelector<HTMLElement>('button[aria-pressed="true"]')
      ?.scrollIntoView?.({ block: 'nearest' });
  }, [picked, catalog.data]);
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
    const columns = [...table.columns, ...table.partition_keys].flatMap((c) => {
      const about = known?.columns.find((k) => k.name === c.name);
      const matches =
        [c.name, c.description, about?.label, about?.description].some(has) ||
        (about && formWords(about).some(has));
      return matches ? [shownLabel(about ?? {}, c.name)] : [];
    });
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
          <ul ref={list} aria-label={t('explore.tables')}>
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
                      <strong>{known ? tableOwnTitle(known) : table.name}</strong>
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
                      {known?.rows != null ? compactKo(known.rows) : '-'}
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
            aria-label={chosen.known ? tableOwnTitle(chosen.known) : chosen.table.name}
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
              view={view}
              onView={setView}
              onOpen={(other) => {
                setFilter('');
                setPicked(`${other.database}.${other.name}`);
              }}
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
  view,
  onView,
  onOpen,
}: {
  projectId: string;
  sourceId: string;
  row: Row;
  snapshot: KnowledgeSnapshot | undefined;
  onAsk?: (question: string) => void;
  view: View;
  onView: (view: View) => void;
  /** Opens another table of this source in its place (one it joins). */
  onOpen: (other: TableKnowledge) => void;
}) {
  const { t } = useTranslation('sources');
  const tabsId = useId();
  const { table, known } = row;
  const sample = useTableSample(projectId, sourceId, table, known);
  const views: readonly View[] = known
    ? VIEWS
    : VIEWS.filter((v) => v === 'columns' || v === 'sample');
  const shownView = views.includes(view) ? view : 'columns';
  const joins = known
    ? (snapshot?.joins ?? []).filter(
        (j) => j.child_table === known.id || j.parent_table === known.id,
      )
    : [];
  const counts: Partial<Record<View, number>> = {
    columns: tableColumns(table, known).length,
    joins: joins.length,
    metrics: known
      ? (snapshot?.metrics ?? []).filter((m) => m.table === known.id && m.status === 'valid').length
      : 0,
  };
  const latest = known ? Object.values(known.latest_partition).join(' · ') : '';
  return (
    <>
      <header className="explorer-head">
        <div>
          <h3>{known ? tableOwnTitle(known) : table.name}</h3>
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
      <div className="explorer-bar">
        <TabList
          className="source-tabs explorer-tabs"
          label={t('explore.tabs')}
          idBase={tabsId}
          tabs={views}
          value={shownView}
          onChange={onView}
          render={(key) => (
            <>
              {t(`explore.tab.${key}`)}
              {counts[key] !== undefined && (
                <span className="explorer-tab-count">{counts[key]}</span>
              )}
            </>
          )}
        />
        {known && onAsk && <AskDialog table={known} snapshot={snapshot} onAsk={onAsk} />}
      </div>
      <div
        role="tabpanel"
        className="explorer-panel"
        data-view={shownView}
        id={panelId(tabsId, shownView)}
        aria-labelledby={tabId(tabsId, shownView)}
      >
        {shownView === 'columns' && (
          <TableColumns table={table} known={known} snapshot={snapshot} />
        )}
        {shownView === 'sample' && <TableSample sample={sample} />}
        {shownView === 'joins' && known && (
          <TableJoins
            table={known}
            joins={joins}
            tables={new Map((snapshot?.tables ?? []).map((k) => [k.id, k]))}
            onOpen={onOpen}
          />
        )}
        {shownView === 'metrics' && known && (
          <TableMetrics table={known} metrics={snapshot?.metrics ?? []} />
        )}
      </div>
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
