import { ArrowDownUp, Code2, Download, GitBranch, Search, Sparkles, X } from 'lucide-react';
import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import { useId, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { KnowledgeSnapshot, TableKnowledge } from '../../lib/knowledge';
import type { Answer, Question } from '../../lib/questions';
import { CopyButton } from '../../components/CopyButton';
import { spring } from '../../components/motion';
import { panelId, TabList, tabId } from '../../components/Tabs';
import { useFormattedSql } from '../../components/SqlView';
import {
  answerColumns,
  cellText,
  compareCells,
  csvCell,
  figure,
  TEXT,
  type ColumnFormat,
} from '../../lib/answer-columns';
import { answerBasis, answerTables } from '../../lib/answer-basis';
import { useGrownOnce } from '../../lib/grown-once';
import type { AnswerTrace } from '../source/knowledge-search';
import { AnswerBasisDialog } from './AnswerBasisDialog';
import { SqlDialog } from './SqlDialog';
import './answer-desk.css';

type Tab = 'data' | 'next' | 'basis';

/**
 * The rows as CSV, with a byte-order mark so Excel reads Korean as it is. Values are
 * written as the answer has them, never as the screen shortens them.
 */
function csvOf(answer: Answer, formats: ColumnFormat[]): string {
  const header = answer.columns.map((c) => csvCell(c, TEXT));
  const rows = answer.rows.map((row) => row.map((v, i) => csvCell(v, formats[i])));
  return '\uFEFF' + [header, ...rows].map((cells) => cells.join(',')).join('\n');
}

function download(name: string, text: string) {
  const url = URL.createObjectURL(new Blob([text], { type: 'text/csv;charset=utf-8' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  link.click();
  URL.revokeObjectURL(url);
}

/** The table a metric id (`database.table.metric`) is counted on. */
// The tables an answer read, as the knowledge has them now: for what to ask next.
const tablesOf = (answer: Answer, snapshot: KnowledgeSnapshot) =>
  answerTables(answer)
    .map((id) => snapshot.tables.find((t) => t.id === id))
    .filter((t): t is TableKnowledge => Boolean(t));

/**
 * What to ask next, from the knowledge: the ways its table (and the tables it points at)
 * can be broken down that the answer did not use, and the usual turns of a figure.
 * Nothing here is guessed by a model.
 */
function nextQuestions(
  answer: Answer,
  snapshot: KnowledgeSnapshot | undefined,
  t: (key: string, options?: Record<string, unknown>) => string,
): string[] {
  const spec = answer.spec;
  if (!spec || !snapshot) return [];
  const used = new Set(spec.dimensions.map((d) => `${d.table}.${d.column}`));
  const base = tablesOf(answer, snapshot);
  const parents = snapshot.joins
    .filter((j) => base.some((b) => b.id === j.child_table))
    .map((j) => snapshot.tables.find((t) => t.id === j.parent_table))
    .filter((t): t is TableKnowledge => Boolean(t));
  const seen = new Set<string>();
  const breakdowns: string[] = [];
  for (const table of [...base, ...parents]) {
    for (const column of table.columns) {
      if (!['code', 'dimension'].includes(column.role)) continue;
      if (used.has(`${table.id}.${column.name}`)) continue;
      const label = column.label || column.name;
      if (seen.has(label)) continue;
      seen.add(label);
      breakdowns.push(t('desk.next.by', { label }));
    }
  }
  const turns: string[] = [];
  const timed = spec.dimensions.some((d) => d.time_grain);
  if (!timed) turns.push(t('desk.next.monthly'));
  if (spec.period) turns.push(t('desk.next.previous'));
  if (spec.dimensions.length > 0) turns.push(t('desk.next.top'));
  return [...breakdowns.slice(0, 5), ...turns];
}

// More rows than this and the desk offers to find among them.
const SEARCHABLE = 8;
// Up to this many rows move to their places when sorted; more are simply laid again.
const MOVING = 60;

/**
 * One row of figures, said as figures: each value large, with its column's name, and the
 * short form beside every digit where it reads quicker (9,362만).
 */
function FigureTiles({
  answer,
  formats,
  grown,
}: {
  answer: Answer;
  formats: ColumnFormat[];
  grown: boolean;
}) {
  const row = answer.rows[0];
  const still = useReducedMotion() ?? false;
  return (
    <dl className="desk-figures">
      {answer.columns.map((column, i) => {
        const full = cellText(row[i], formats[i], true);
        const short = cellText(row[i], formats[i]);
        return (
          <motion.div
            key={column}
            className="desk-figure"
            data-kind={formats[i].kind}
            initial={grown || still ? false : { opacity: 0, y: 10, filter: 'blur(6px)' }}
            animate={{ opacity: 1, y: 0, filter: 'blur(0px)' }}
            transition={{ duration: 0.42, delay: i * 0.07, ease: [0.22, 1, 0.36, 1] }}
          >
            <dt>{column}</dt>
            <dd>
              <strong>{full}</strong>
              {short !== full && <small>{short}</small>}
            </dd>
          </motion.div>
        );
      })}
    </dl>
  );
}

function DataTab({ answer, snapshot }: { answer: Answer; snapshot?: KnowledgeSnapshot }) {
  const { t } = useTranslation('project');
  const [sort, setSort] = useState<{ at: number; up: boolean } | null>(null);
  const [filter, setFilter] = useState('');
  const formats = useMemo(() => answerColumns(answer, snapshot), [answer, snapshot]);
  // Shown grown once in this tab per answer: put away and opened again, it does not replay.
  const grown = useGrownOnce(`desk-data:${answer.question}:${answer.sql ?? ''}`);
  const rows = useMemo(() => {
    const words = filter.trim().toLowerCase();
    const indexed = answer.rows.map((cells, at) => ({ cells, at }));
    const shown = words
      ? indexed.filter((r) => r.cells.some((v) => (v ?? '').toLowerCase().includes(words)))
      : indexed;
    if (!sort) return shown;
    const format = formats[sort.at];
    return [...shown].sort((a, b) => {
      const [x, y] = [a.cells[sort.at], b.cells[sort.at]];
      // An empty cell stays last whichever way the column is sorted.
      if (x === null || y === null) return compareCells(x, y, format);
      const order = compareCells(x, y, format);
      return sort.up ? order : -order;
    });
  }, [answer.rows, filter, sort, formats]);
  // A column of figures none below zero is drawn under its numbers as a share of its
  // largest, so the eye finds the large and the small without reading every digit.
  const largest = useMemo(
    () =>
      formats.map((format, i) => {
        if (answer.rows.length < 2) return null;
        const values = answer.rows.map((r) => figure(r[i], format));
        if (values.every((v) => v === null) || values.some((v) => v !== null && v < 0)) return null;
        const top = Math.max(...values.map((v) => v ?? 0));
        return top > 0 ? top : null;
      }),
    [answer.rows, formats],
  );
  const sql = answer.sql_pretty || answer.sql;
  const laidSql = useFormattedSql(sql ?? '');
  const [showSql, setShowSql] = useState(false);
  const moving = rows.length <= MOVING;
  const Row = moving ? motion.tr : 'tr';
  return (
    <div className="desk-data">
      {answer.rows.length === 1 ? (
        <FigureTiles answer={answer} formats={formats} grown={grown} />
      ) : (
        <>
          <div className="desk-tools">
            {answer.rows.length > SEARCHABLE && (
              <label className="desk-filter">
                <Search size={13} aria-hidden="true" />
                <input
                  aria-label={t('desk.filter')}
                  placeholder={t('desk.filter')}
                  value={filter}
                  onChange={(event) => setFilter(event.target.value)}
                />
              </label>
            )}
            <small>
              {answer.rows.length > SEARCHABLE
                ? t('desk.rows', { shown: rows.length, count: answer.rows.length })
                : t('desk.rowsAll', { count: answer.rows.length })}
            </small>
          </div>
          {/* Reachable by Tab and scrolled by the arrow keys, its bar hidden or not. */}
          <div
            className="desk-table"
            tabIndex={0}
            role="region"
            aria-label={t('answer.table')}
            data-grown={grown || undefined}
          >
            <table>
              <thead>
                <tr>
                  {answer.columns.map((column, i) => (
                    <th
                      key={column}
                      data-numeric={formats[i].numeric || undefined}
                      aria-sort={
                        sort?.at === i ? (sort.up ? 'ascending' : 'descending') : undefined
                      }
                    >
                      <button
                        type="button"
                        aria-label={t('desk.sortBy', { column })}
                        onClick={() =>
                          setSort((s) =>
                            s?.at === i ? { at: i, up: !s.up } : { at: i, up: false },
                          )
                        }
                      >
                        {column}
                        <ArrowDownUp
                          size={11}
                          aria-hidden="true"
                          data-on={sort?.at === i || undefined}
                        />
                      </button>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map(({ cells, at }, r) => (
                  <Row
                    key={at}
                    {...(moving ? { layout: 'position' as const, transition: spring } : {})}
                    style={{ ['--r' as string]: Math.min(r, 16) }}
                  >
                    {cells.map((value, i) => {
                      const top = largest[i];
                      const share = top === null ? null : (figure(value, formats[i]) ?? 0) / top;
                      return (
                        <td
                          key={i}
                          data-numeric={formats[i].numeric || undefined}
                          data-kind={formats[i].kind}
                        >
                          {cellText(value, formats[i], true)}
                          {share !== null && (
                            <span
                              className="desk-bar"
                              aria-hidden="true"
                              style={{ ['--share' as string]: share.toFixed(4) }}
                            />
                          )}
                        </td>
                      );
                    })}
                  </Row>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
      <div className="desk-actions">
        <button
          type="button"
          onClick={() =>
            download(`${answer.question.slice(0, 40) || 'knoria'}.csv`, csvOf(answer, formats))
          }
        >
          <Download size={13} aria-hidden="true" />
          {t('desk.csv')}
        </button>
        {sql && (
          <button type="button" onClick={() => setShowSql(true)}>
            <Code2 size={13} aria-hidden="true" />
            {t('basis.showSql')}
          </button>
        )}
        {sql && (
          <CopyButton
            text={laidSql}
            said={{
              copy: t('desk.copySql'),
              copied: t('desk.copied'),
              failed: t('desk.copyFailed'),
            }}
          />
        )}
      </div>
      {sql && <SqlDialog sql={sql} open={showSql} onClose={() => setShowSql(false)} />}
    </div>
  );
}

function BasisTab({
  question,
  answer,
  snapshot,
  onOpenKnowledge,
}: {
  question: Question;
  answer: Answer;
  snapshot: KnowledgeSnapshot | undefined;
  onOpenKnowledge: (trace: AnswerTrace) => void;
}) {
  const { t } = useTranslation('project');
  const [flow, setFlow] = useState(false);
  const spec = answer.spec;
  // What was read is only what the engine recorded with the answer.
  const read = answerBasis(answer, snapshot).read;
  // How the answer came to be, as one strand from what was asked to what came out: only
  // the steps it has, each with what it was.
  const steps: { step: string; values: string[] }[] = [
    {
      step: 'terms',
      values: [
        ...(spec?.used_terms ?? []),
        ...(spec?.assumed_terms ?? []).map((a) => `${a.term} (${t('desk.basis.assumed')})`),
      ],
    },
    { step: 'measures', values: spec?.measures.map((m) => m.label) ?? [] },
    { step: 'tables', values: read?.tables.map((table) => table.label) ?? [] },
    { step: 'filters', values: read?.conditions ?? [] },
    { step: 'rules', values: read?.rules ?? [] },
    { step: 'period', values: read?.periods ?? [] },
    { step: 'dimensions', values: spec?.dimensions.map((d) => d.label) ?? [] },
  ].filter((s) => s.values.length);
  const single = answer.rows.length === 1 && answer.columns.length === 1;
  const result = single
    ? `${answer.columns[0]} ${cellText(answer.rows[0][0], answerColumns(answer, snapshot)[0], true)}`
    : t('desk.basis.resultRows', { rows: answer.rows.length, columns: answer.columns.length });
  const engine = answer.engine || 'queryspec';
  return (
    <div className="desk-basis">
      <p className="desk-basis-path">
        <span>{t('desk.basis.path')}</span>
        <strong data-engine={engine}>
          {t(`basis.engine.${engine}` as never, { defaultValue: engine })}
        </strong>
      </p>
      {!spec && <p className="desk-empty">{t('desk.basis.noSpec')}</p>}
      {!read && (
        <p className="desk-empty">
          {t('basis.notRecorded')} · {t('basis.notRecordedWhy')}
        </p>
      )}
      <ol className="desk-strand" aria-label={t('desk.basis.strand')}>
        {steps.map(({ step, values }, i) => (
          <li key={step} style={{ ['--i' as string]: i }}>
            <span className="desk-strand-node" aria-hidden="true" />
            <span className="desk-strand-title">{t(`desk.basis.${step}` as never)}</span>
            <span className="desk-strand-values">
              {values.map((v) => (
                <span key={v}>{v}</span>
              ))}
            </span>
          </li>
        ))}
        <li className="desk-strand-result" style={{ ['--i' as string]: steps.length }}>
          <span className="desk-strand-node" aria-hidden="true" />
          <span className="desk-strand-title">{t('desk.basis.result')}</span>
          <span className="desk-strand-values">
            <strong>{result}</strong>
          </span>
        </li>
      </ol>
      <button type="button" className="desk-flow" onClick={() => setFlow(true)}>
        <GitBranch size={14} aria-hidden="true" />
        {t('desk.basis.openFlow')}
      </button>
      {flow && (
        <AnswerBasisDialog
          question={question}
          snapshot={snapshot}
          onClose={() => setFlow(false)}
          onOpenGraph={(tableIds, terms) => {
            setFlow(false);
            onOpenKnowledge({
              title:
                answer.question.length > 40 ? `${answer.question.slice(0, 40)}…` : answer.question,
              tables: tableIds,
              terms,
            });
          }}
        />
      )}
    </div>
  );
}

/**
 * One answer worked on, in a panel that comes in from the side when it is asked for: its
 * data to sort, filter and take away, what to ask next from the knowledge, and what it
 * was counted from. The conversation's other results sit above it, to move between. It
 * sits beside the conversation, not over it: the conversation can still be read and asked
 * in. Escape or the close button put it away, and the focus goes back where it came from.
 */
export function AnswerDesk({
  answered,
  picked,
  snapshot,
  onPick,
  onAsk,
  onOpenKnowledge,
  open,
  onClose,
}: {
  /** The conversation's answered questions, oldest first. */
  answered: Question[];
  picked: Question | undefined;
  snapshot: KnowledgeSnapshot | undefined;
  onPick: (id: string) => void;
  onAsk: (text: string) => void;
  onOpenKnowledge: (trace: AnswerTrace) => void;
  open: boolean;
  onClose: () => void;
}) {
  const { t } = useTranslation('project');
  const [tab, setTab] = useState<Tab>('data');
  const ids = useId();
  const head = useRef<HTMLHeadingElement>(null);
  // Opening gives the panel the focus; closing gives it back to what opened it.
  const opener = useRef<HTMLElement | null>(null);
  useLayoutEffect(() => {
    if (open) {
      opener.current = document.activeElement as HTMLElement | null;
      head.current?.focus();
    } else {
      opener.current?.focus();
      opener.current = null;
    }
  }, [open]);
  const answer = picked?.answer;
  const shown = open && picked && answer;
  return (
    <AnimatePresence>
      {shown && (
        <motion.aside
          key="desk"
          className="glass answer-desk"
          data-strength="strong"
          data-refract=""
          aria-label={t('desk.title')}
          initial={{ x: 48, opacity: 0 }}
          animate={{ x: 0, opacity: 1 }}
          exit={{ x: 48, opacity: 0 }}
          transition={spring.panel}
          onKeyDown={(event) => {
            if (event.key === 'Escape') {
              event.stopPropagation();
              onClose();
            }
          }}
        >
          {answered.length > 1 && (
            <TabList
              className="desk-shelf"
              label={t('desk.shelf')}
              idBase={`${ids}-shelf`}
              tabs={answered.map((q) => q.id)}
              value={picked.id}
              onChange={onPick}
              render={(id) => answered.find((q) => q.id === id)!.question}
            />
          )}
          <header className="desk-head">
            <div>
              <small>{t('desk.title')}</small>
              <h3 ref={head} tabIndex={-1} title={picked.question}>
                {picked.question}
              </h3>
            </div>
            <button
              type="button"
              className="drill-close"
              aria-label={t('close', { ns: 'common' })}
              onClick={onClose}
            >
              <X size={16} aria-hidden="true" />
            </button>
          </header>
          <TabList
            className="desk-tabs"
            label={t('desk.title')}
            idBase={ids}
            tabs={['data', 'basis', 'next'] as const}
            value={tab}
            onChange={setTab}
            render={(key) => t(`desk.tab.${key}`)}
          />
          <div
            className="desk-body"
            key={picked.id}
            role="tabpanel"
            id={panelId(ids, tab)}
            aria-labelledby={tabId(ids, tab)}
          >
            {tab === 'data' && <DataTab key={picked.id} answer={answer} snapshot={snapshot} />}
            {tab === 'next' && <NextTab answer={answer} snapshot={snapshot} onAsk={onAsk} />}
            {tab === 'basis' && (
              <BasisTab
                question={picked}
                answer={answer}
                snapshot={snapshot}
                onOpenKnowledge={onOpenKnowledge}
              />
            )}
          </div>
        </motion.aside>
      )}
    </AnimatePresence>
  );
}

function NextTab({
  answer,
  snapshot,
  onAsk,
}: {
  answer: Answer;
  snapshot: KnowledgeSnapshot | undefined;
  onAsk: (text: string) => void;
}) {
  const { t } = useTranslation('project');
  const next = nextQuestions(answer, snapshot, (key, options) => t(key as never, options));
  return next.length ? (
    <div className="desk-next">
      <p>{t('desk.nextNote')}</p>
      {next.map((text) => (
        <button key={text} type="button" onClick={() => onAsk(text)}>
          <Sparkles size={13} aria-hidden="true" />
          {text}
        </button>
      ))}
    </div>
  ) : (
    <p className="desk-empty">{t('desk.noNext')}</p>
  );
}
