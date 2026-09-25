import {
  ArrowDownUp,
  Check,
  Copy,
  Download,
  GitBranch,
  Search,
  Sparkles,
  Table2,
} from 'lucide-react';
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { KnowledgeSnapshot, TableKnowledge } from '../../lib/knowledge';
import type { Answer, Question } from '../../lib/questions';
import { answerTables } from '../../lib/answer-basis';
import type { AnswerTrace } from '../source/knowledge-search';
import { AnswerBasisDialog } from './AnswerBasisDialog';
import './answer-desk.css';

type Tab = 'data' | 'next' | 'basis';

const number = (value: string | null) => {
  if (value === null || value.trim() === '') return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
};

/** The rows as CSV, with a byte-order mark so Excel reads Korean as it is. */
function csvOf(answer: Answer): string {
  const cell = (v: string | null) => {
    const s = v ?? '';
    return /[",\n]/.test(s) ? `"${s.replaceAll('"', '""')}"` : s;
  };
  const lines = [answer.columns, ...answer.rows].map((row) => row.map(cell).join(','));
  return '﻿' + lines.join('\n');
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

function DataTab({ answer }: { answer: Answer }) {
  const { t } = useTranslation('project');
  const [sort, setSort] = useState<{ at: number; up: boolean } | null>(null);
  const [filter, setFilter] = useState('');
  const [copied, setCopied] = useState(false);
  const rows = useMemo(() => {
    const words = filter.trim().toLowerCase();
    const shown = words
      ? answer.rows.filter((r) => r.some((v) => (v ?? '').toLowerCase().includes(words)))
      : answer.rows;
    if (!sort) return shown;
    return [...shown].sort((a, b) => {
      const [x, y] = [a[sort.at], b[sort.at]];
      const [nx, ny] = [number(x), number(y)];
      const order =
        nx !== null && ny !== null ? nx - ny : (x ?? '').localeCompare(y ?? '', undefined);
      return sort.up ? order : -order;
    });
  }, [answer.rows, filter, sort]);
  const numeric = answer.columns.map((_, i) =>
    answer.rows.every((r) => r[i] === null || number(r[i]) !== null),
  );
  const sql = answer.sql_pretty || answer.sql;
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
      <div className="desk-table">
        <table>
          <thead>
            <tr>
              {answer.columns.map((column, i) => (
                <th key={column} data-numeric={numeric[i] || undefined}>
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
                  <td key={i} data-numeric={numeric[i] || undefined}>
                    {value === null ? '—' : numeric[i] ? Number(value).toLocaleString() : value}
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
          onClick={() => download(`${answer.question.slice(0, 40) || 'knoria'}.csv`, csvOf(answer))}
        >
          <Download size={13} aria-hidden="true" />
          {t('desk.csv')}
        </button>
        {sql && (
          <button
            type="button"
            onClick={() => {
              void navigator.clipboard?.writeText(sql);
              setCopied(true);
              setTimeout(() => setCopied(false), 1500);
            }}
          >
            {copied ? (
              <Check size={13} aria-hidden="true" />
            ) : (
              <Copy size={13} aria-hidden="true" />
            )}
            {copied ? t('desk.copied') : t('desk.copySql')}
          </button>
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

/**
 * The desk before an answer: a faint desk of its own shape, shimmering, and what it
 * will hold coming up one by one; faster while an answer is being made.
 */
function DeskWaiting({ waiting }: { waiting: boolean }) {
  const { t } = useTranslation('project');
  const features = [
    { icon: Table2, key: 'data' },
    { icon: Sparkles, key: 'next' },
    { icon: GitBranch, key: 'basis' },
  ] as const;
  return (
    <div className="desk-waiting" data-waiting={waiting || undefined}>
      <div className="desk-waiting-mark" aria-hidden="true">
        <span className="desk-waiting-ring" />
        <span className="desk-waiting-ring second" />
        <img src="/brand-mark.svg" alt="" />
      </div>
      <p className="desk-waiting-title">
        {waiting ? t('desk.waiting.making') : t('desk.waiting.idle')}
      </p>
      <div className="desk-ghost" aria-hidden="true">
        <div className="desk-ghost-tabs">
          <span />
          <span />
          <span />
        </div>
        {[72, 54, 88, 40, 64].map((width, i) => (
          <div key={i} className="desk-ghost-row" style={{ animationDelay: `${i * 90}ms` }}>
            <span style={{ width: `${width}%` }} />
            <span />
          </div>
        ))}
      </div>
      <ul className="desk-waiting-features">
        {features.map(({ icon: Icon, key }, i) => (
          <li key={key} style={{ animationDelay: `${300 + i * 180}ms` }}>
            <Icon size={15} aria-hidden="true" />
            <span>
              <strong>{t(`desk.tab.${key}`)}</strong>
              <small>{t(`desk.waiting.${key}`)}</small>
            </span>
          </li>
        ))}
      </ul>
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
}: {
  /** A question of the conversation is being answered. */
  waiting?: boolean;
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
  const answer = picked?.answer;
  if (!picked || !answer) {
    return (
      <aside className="answer-desk" aria-label={t('desk.title')}>
        <DeskWaiting waiting={waiting} />
      </aside>
    );
  }
  const next = nextQuestions(answer, snapshot, (key, options) => t(key as never, options));
  return (
    <aside className="answer-desk" aria-label={t('desk.title')}>
      {answered.length > 1 && (
        <div className="desk-shelf" role="tablist" aria-label={t('desk.shelf')}>
          {answered.map((q) => (
            <button
              key={q.id}
              type="button"
              role="tab"
              aria-selected={q.id === picked.id}
              title={q.question}
              onClick={() => onPick(q.id)}
            >
              {q.question}
            </button>
          ))}
        </div>
      )}
      <header className="desk-head">
        <small>{t('desk.title')}</small>
        <h3 title={picked.question}>{picked.question}</h3>
      </header>
      <div className="desk-tabs" role="tablist">
        {(['data', 'next', 'basis'] as const).map((key) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={tab === key}
            onClick={() => setTab(key)}
          >
            {t(`desk.tab.${key}`)}
          </button>
        ))}
      </div>
      <div className="desk-body">
        {tab === 'data' && <DataTab key={picked.id} answer={answer} />}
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
    </aside>
  );
}
