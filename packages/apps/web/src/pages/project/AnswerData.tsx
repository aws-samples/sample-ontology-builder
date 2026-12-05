import { Search, Sparkles } from 'lucide-react';
import { motion, useReducedMotion } from 'motion/react';
import { Fragment, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { KnowledgeSnapshot, TableKnowledge } from '../../lib/knowledge';
import type { Answer } from '../../lib/questions';
import {
  answerColumns,
  cellText,
  compareCells,
  csvCell,
  TEXT,
  type ColumnFormat,
} from '../../lib/answer-columns';
import { answerTables } from '../../lib/answer-basis';
import { useGrownOnce } from '../../lib/grown-once';
import { ResultTable } from './ResultTable';
import { AnswerPopulation } from './AnswerPopulation';
import { CalculationAvailability } from './CalculationAvailability';
import './answer-data.css';
import { AnswerAssumptions } from './AnswerAssumptions';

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

/** A record's IDs and attributes are read together, with their exact values. */
function RecordDetails({ answer, formats }: { answer: Answer; formats: ColumnFormat[] }) {
  const row = answer.rows[0];
  return (
    <dl className="desk-record">
      {answer.columns.map((column, index) => (
        <Fragment key={`${column}:${index}`}>
          <dt>{column}</dt>
          <dd data-kind={formats[index].kind}>{cellText(row[index], formats[index], true)}</dd>
        </Fragment>
      ))}
    </dl>
  );
}

export function AnswerData({
  answer,
  snapshot,
  selectedRow,
  onSelectRow,
}: {
  answer: Answer;
  snapshot?: KnowledgeSnapshot;
  selectedRow?: number | null;
  onSelectRow?: (at: number) => void;
}) {
  const { t } = useTranslation('project');
  const [sort, setSort] = useState<{ at: number; up: boolean } | null>(null);
  const [filter, setFilter] = useState('');
  const formats = useMemo(() => answerColumns(answer, snapshot), [answer, snapshot]);
  const figures =
    answer.columns.length > 0 &&
    answer.columns.length <= 4 &&
    formats.every((format) => format.kind === 'measure' && format.numeric);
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
  return (
    <div className="desk-data">
      <CalculationAvailability answer={answer} />
      <AnswerAssumptions answer={answer} />
      <AnswerPopulation answer={answer} snapshot={snapshot} />
      {answer.rows.length === 1 ? (
        figures ? (
          <FigureTiles answer={answer} formats={formats} grown={grown} />
        ) : (
          <RecordDetails answer={answer} formats={formats} />
        )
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
          <ResultTable
            className="desk-table"
            answer={answer}
            formats={formats}
            rows={rows}
            full
            grown={grown}
            sort={sort}
            onSort={(at) => setSort((s) => (s?.at === at ? { at, up: !s.up } : { at, up: false }))}
            selectedRow={selectedRow}
            onSelectRow={onSelectRow}
          />
        </>
      )}
      {answer.rows.length === 1 && onSelectRow && (
        <button
          type="button"
          className="answer-explorer-link"
          aria-pressed={selectedRow === 0}
          onClick={() => onSelectRow(0)}
        >
          {t('explorer.selectResult')}
        </button>
      )}
    </div>
  );
}

export function AnswerNextQuestions({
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

export function downloadAnswerCsv(answer: Answer, snapshot?: KnowledgeSnapshot) {
  download(
    `${answer.question.slice(0, 40) || 'knoria'}.csv`,
    csvOf(answer, answerColumns(answer, snapshot)),
  );
}
