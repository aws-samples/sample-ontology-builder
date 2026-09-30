import { ArrowDownUp, Download, GitBranch, Search, Sparkles } from 'lucide-react';
import { useId, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { KnowledgeSnapshot, TableKnowledge } from '../../lib/knowledge';
import type { Answer, Question } from '../../lib/questions';
import { CopyButton } from '../../components/CopyButton';
import { panelId, TabList, tabId } from '../../components/Tabs';
import { useFormattedSql } from '../../components/SqlView';
import {
  answerColumns,
  cellText,
  compareCells,
  csvCell,
  TEXT,
  type ColumnFormat,
} from '../../lib/answer-columns';
import { answerTables } from '../../lib/answer-basis';
import type { AnswerTrace } from '../source/knowledge-search';
import { AnswerBasisDialog } from './AnswerBasisDialog';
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
const tablesOf = answerTables;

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

function DataTab({ answer, snapshot }: { answer: Answer; snapshot?: KnowledgeSnapshot }) {
  const { t } = useTranslation('project');
  const [sort, setSort] = useState<{ at: number; up: boolean } | null>(null);
  const [filter, setFilter] = useState('');
  const formats = useMemo(() => answerColumns(answer, snapshot), [answer, snapshot]);
  const rows = useMemo(() => {
    const words = filter.trim().toLowerCase();
    const shown = words
      ? answer.rows.filter((r) => r.some((v) => (v ?? '').toLowerCase().includes(words)))
      : answer.rows;
    if (!sort) return shown;
    const format = formats[sort.at];
    return [...shown].sort((a, b) => {
      const [x, y] = [a[sort.at], b[sort.at]];
      // An empty cell stays last whichever way the column is sorted.
      if (x === null || y === null) return compareCells(x, y, format);
      const order = compareCells(x, y, format);
      return sort.up ? order : -order;
    });
  }, [answer.rows, filter, sort, formats]);
  const sql = answer.sql_pretty || answer.sql;
  const laidSql = useFormattedSql(sql ?? '');
  return (
    <div className="desk-data">
      <div className="desk-tools">
        <label className="desk-filter">
          <Search size={13} aria-hidden="true" />
          <input
            aria-label={t('desk.filter')}
            placeholder={t('desk.filter')}
            value={filter}
            onChange={(event) => setFilter(event.target.value)}
          />
        </label>
        <small>{t('desk.rows', { shown: rows.length, count: answer.rows.length })}</small>
      </div>
      {/* Reachable by Tab and scrolled by the arrow keys, its bar hidden or not. */}
      <div className="desk-table" tabIndex={0} role="region" aria-label={t('answer.table')}>
        <table>
          <thead>
            <tr>
              {answer.columns.map((column, i) => (
                <th
                  key={column}
                  data-numeric={formats[i].numeric || undefined}
                  aria-sort={sort?.at === i ? (sort.up ? 'ascending' : 'descending') : undefined}
                >
                  <button
                    type="button"
                    aria-label={t('desk.sortBy', { column })}
                    onClick={() =>
                      setSort((s) => (s?.at === i ? { at: i, up: !s.up } : { at: i, up: false }))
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
            {rows.map((row, r) => (
              <tr key={r}>
                {row.map((value, i) => (
                  <td key={i} data-numeric={formats[i].numeric || undefined}>
                    {cellText(value, formats[i], true)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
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
  const tables = tablesOf(answer, snapshot);
  const rules = tables.flatMap((table) =>
    table.columns
      .filter((c) => c.excludes_rows_when)
      .map((c) => `${c.label || c.name} = ${c.excludes_rows_when}`),
  );
  const rows: [string, string[]][] = spec
    ? [
        [t('desk.basis.measures'), spec.measures.map((m) => m.label)],
        [t('desk.basis.dimensions'), spec.dimensions.map((d) => d.label)],
        [
          t('desk.basis.filters'),
          (spec.filters ?? []).map(
            (f) => `${f.column} ${f.op} ${Array.isArray(f.value) ? f.value.join(', ') : f.value}`,
          ),
        ],
        [t('desk.basis.period'), spec.period ? [`${spec.period.start} ~ ${spec.period.end}`] : []],
        [t('desk.basis.tables'), tables.map((table) => table.label || table.name)],
        [
          t('desk.basis.terms'),
          [
            ...(spec.used_terms ?? []),
            ...(spec.assumed_terms ?? []).map((a) => `${a.term} (${t('desk.basis.assumed')})`),
          ],
        ],
        [t('desk.basis.rules'), rules],
      ]
    : [];
  return (
    <div className="desk-basis">
      {!spec ? (
        <p className="desk-empty">{t('desk.basis.noSpec')}</p>
      ) : (
        <dl>
          {rows
            .filter(([, values]) => values.length)
            .map(([title, values]) => (
              <div key={title}>
                <dt>{title}</dt>
                <dd>
                  {values.map((v) => (
                    <span key={v}>{v}</span>
                  ))}
                </dd>
              </div>
            ))}
        </dl>
      )}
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

/** The Knoria mark, turning its ring while an answer is made. */
function MarkLoading({ size = 'large' }: { size?: 'large' | 'small' }) {
  return (
    <span className="desk-mark-loading" data-size={size} aria-hidden="true">
      <span className="desk-mark-ring" />
      <img src="/brand-mark.svg" alt="" />
    </span>
  );
}

/** An answer's data on its way, and nothing yet on the desk: the mark and a line. */
function DeskWaiting() {
  const { t } = useTranslation('project');
  return (
    <div className="desk-waiting" role="status">
      <MarkLoading />
      <p>{t('desk.waiting.making')}</p>
    </div>
  );
}

/**
 * Beside the conversation, one answer worked on: its data to sort, filter and take
 * away, what to ask next from the knowledge, and what it was counted from. The
 * conversation's results sit above it, to move between.
 */
export function AnswerDesk({
  answered,
  picked,
  snapshot,
  onPick,
  onAsk,
  onOpenKnowledge,
  waiting = false,
  arrived = false,
}: {
  /** A question of the conversation is fetching its data (not merely being read). */
  waiting?: boolean;
  /** The answer on the desk is the one just asked for, come in. */
  arrived?: boolean;
  /** The conversation's answered questions, oldest first. */
  answered: Question[];
  picked: Question | undefined;
  snapshot: KnowledgeSnapshot | undefined;
  onPick: (id: string) => void;
  onAsk: (text: string) => void;
  onOpenKnowledge: (trace: AnswerTrace) => void;
}) {
  const { t } = useTranslation('project');
  const [tab, setTab] = useState<Tab>('data');
  const shelfId = useId();
  const tabsId = useId();
  // An answer just come in is shown by its data, whichever tab the one before was read by.
  const [shown, setShown] = useState(picked?.id);
  if (picked && picked.id !== shown) {
    setShown(picked.id);
    if (arrived) setTab('data');
  }
  const answer = picked?.answer;
  // Nothing to work on: the desk is not there, until an answer's data is on its way.
  if (!picked || !answer) {
    return waiting ? (
      <aside className="answer-desk desk-only-waiting" aria-label={t('desk.title')}>
        <DeskWaiting />
      </aside>
    ) : null;
  }
  const next = nextQuestions(answer, snapshot, (key, options) => t(key as never, options));
  return (
    <aside className="answer-desk" aria-label={t('desk.title')} data-arrived={arrived || undefined}>
      {waiting && (
        <p className="desk-making" role="status">
          <MarkLoading size="small" />
          {t('desk.waiting.next')}
        </p>
      )}
      {answered.length > 1 && (
        <TabList
          className="desk-shelf"
          label={t('desk.shelf')}
          tabs={answered.map((q) => q.id)}
          value={picked.id}
          onChange={onPick}
          idBase={shelfId}
          render={(id) => {
            const question = answered.find((q) => q.id === id)?.question;
            return <span title={question}>{question}</span>;
          }}
        />
      )}
      <div
        className="desk-answer"
        {...(answered.length > 1 && {
          role: 'tabpanel',
          id: panelId(shelfId, picked.id),
          'aria-labelledby': tabId(shelfId, picked.id),
        })}
      >
        <header className="desk-head">
          <small>{t('desk.title')}</small>
          <h3 title={picked.question}>{picked.question}</h3>
        </header>
        <TabList
          className="desk-tabs"
          label={picked.question}
          tabs={['data', 'next', 'basis'] as const}
          value={tab}
          onChange={setTab}
          idBase={tabsId}
          render={(key) => t(`desk.tab.${key}`)}
        />
        <div
          className="desk-body"
          key={picked.id}
          role="tabpanel"
          id={panelId(tabsId, tab)}
          aria-labelledby={tabId(tabsId, tab)}
        >
          {tab === 'data' && <DataTab key={picked.id} answer={answer} snapshot={snapshot} />}
          {tab === 'next' &&
            (next.length ? (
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
            ))}
          {tab === 'basis' && (
            <BasisTab
              question={picked}
              answer={answer}
              snapshot={snapshot}
              onOpenKnowledge={onOpenKnowledge}
            />
          )}
        </div>
      </div>
    </aside>
  );
}
