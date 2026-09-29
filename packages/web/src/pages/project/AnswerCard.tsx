import {
  AlertTriangle,
  BookPlus,
  Check,
  Info,
  ListTree,
  Loader2,
  MessageSquareReply,
  RotateCcw,
  Route,
  Sparkles,
  FileText,
} from 'lucide-react';
import { useEffect, useState, type ReactNode } from 'react';
import { Trans, useTranslation } from 'react-i18next';
import i18n from '../../i18n';
import { Dialog } from '../../components/Dialog';
import { SqlView } from '../../components/SqlView';
import { formatBytes } from '../../lib/analyses';
import { measureReadings } from '../../lib/answer-values';
import { compactKo, fullKo, toNumber, type Reading } from '../../lib/format';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { sayNote } from '../../lib/notes';
import type {
  Answer,
  ClarifyReply,
  DocumentEvidence,
  Fallthrough,
  Question,
} from '../../lib/questions';
import { ClarifyCard } from './ClarifyCard';
import './answer-chat.css';
import { jobError } from '../../lib/jobs';

type ColumnKind = 'time' | 'label' | 'measure';

/** The answer's columns: dimensions (with name columns beside codes), then measures. */
function kinds(answer: Answer): ColumnKind[] {
  const measures = answer.spec?.measures.length ?? 0;
  const timeLabels = new Set(
    (answer.spec?.dimensions ?? []).filter((d) => d.time_grain).map((d) => d.label),
  );
  return answer.columns.map((label, index) =>
    index >= answer.columns.length - measures
      ? 'measure'
      : timeLabels.has(label)
        ? 'time'
        : 'label',
  );
}

function timeText(value: string | null, grain: string | null | undefined): string {
  if (!value) return '';
  const [y, m, d] = value.slice(0, 10).split('-');
  if (grain === 'month') return i18n.t('project:answer.month', { y, m: Number(m) });
  if (grain === 'year') return i18n.t('project:answer.year', { y });
  return i18n.t('project:answer.day', { m: Number(m), d: Number(d) });
}

/** The most lines one chart draws: past it lines are not told apart, and the table says it. */
const MOST_SERIES = 4;

/** Rows few enough that the table is the answer even under a chart. */
const SMALL_TABLE_ROWS = 12;

/** One line: a group's values along the chart's times (null where the group has no row). */
type Series = { name: string; values: (number | null)[] };

function LineChart({
  xs,
  series,
  label,
  reading,
}: {
  xs: string[];
  series: Series[];
  label: string;
  reading: Reading;
}) {
  const { t } = useTranslation('project');
  const width = 640;
  const height = 180;
  const pad = { left: 8, right: 8, top: 16, bottom: 26 };
  const values = series.flatMap((s) => s.values.filter((v): v is number => v !== null));
  const max = Math.max(...values, 0);
  const min = Math.min(...values, 0);
  const span = max - min || 1;
  const x = (i: number) =>
    pad.left + (xs.length === 1 ? 0.5 : i / (xs.length - 1)) * (width - pad.left - pad.right);
  const y = (v: number) => pad.top + (1 - (v - min) / span) * (height - pad.top - pad.bottom);
  // A line is broken where its group has no row, not drawn across the gap.
  const lineOf = (points: (number | null)[]) =>
    points
      .map((v, i) =>
        v === null ? '' : `${i && points[i - 1] !== null ? 'L' : 'M'} ${x(i)} ${y(v)}`,
      )
      .filter(Boolean)
      .join(' ');
  const ticks = [0, Math.floor((xs.length - 1) / 2), xs.length - 1].filter(
    (v, i, all) => all.indexOf(v) === i,
  );
  const tickText = ticks.map((i) => (
    <text
      key={i}
      x={x(i)}
      y={height - 6}
      textAnchor={i === 0 ? 'start' : i === xs.length - 1 ? 'end' : 'middle'}
      className="answer-chart-tick"
    >
      {xs[i]}
    </text>
  ));
  if (series.length > 1) {
    return (
      <>
        <svg
          className="answer-chart"
          viewBox={`0 0 ${width} ${height}`}
          role="img"
          aria-label={t('answer.trend', { label })}
        >
          {series.map((s, index) => (
            <path
              key={s.name}
              d={lineOf(s.values)}
              className="answer-chart-line"
              data-series={index}
            />
          ))}
          {tickText}
        </svg>
        <ul className="answer-chart-legend" aria-label={label}>
          {series.map((s, index) => (
            <li key={s.name} data-series={index}>
              {s.name}
            </li>
          ))}
        </ul>
      </>
    );
  }
  const points = series[0].values.map((v) => v ?? 0);
  const line = lineOf(points);
  const area = `${line} L ${x(points.length - 1)} ${y(min)} L ${x(0)} ${y(min)} Z`;
  const peak = points.reduce((best, v, i) => (v > points[best] ? i : best), 0);
  return (
    <svg
      className="answer-chart"
      viewBox={`0 0 ${width} ${height}`}
      role="img"
      aria-label={t('answer.trend', { label })}
    >
      <path d={area} className="answer-chart-area" />
      <path d={line} className="answer-chart-line" />
      <circle cx={x(peak)} cy={y(points[peak])} r={4} className="answer-chart-peak" />
      <text x={x(peak)} y={y(points[peak]) - 8} textAnchor="middle" className="answer-chart-value">
        {t('answer.peak', { value: compactKo(points[peak], reading) })}
      </text>
      {tickText}
    </svg>
  );
}

/**
 * An answer along time as lines: one per group of its other dimensions (their values
 * together name it), each along the times the answer has. None when there is no time or
 * one row, or more groups than lines can be told apart: the table shows those.
 */
function lineSeries(
  answer: Answer,
  columnKinds: ColumnKind[],
  measureAt: number,
  grain: string | null | undefined,
): { xs: string[]; series: Series[] } | null {
  const timeAt = columnKinds.indexOf('time');
  if (timeAt < 0 || measureAt < 0 || answer.rows.length < 2) return null;
  const groupAt = columnKinds.flatMap((kind, index) => (kind === 'label' ? [index] : []));
  const times = [...new Set(answer.rows.map((row) => String(row[timeAt])))].sort((a, b) =>
    a.localeCompare(b),
  );
  const groups = new Map<string, Map<string, number>>();
  for (const row of answer.rows) {
    const name = groupAt.map((index) => row[index] ?? '—').join(' · ');
    if (!groups.has(name)) groups.set(name, new Map());
    groups.get(name)!.set(String(row[timeAt]), toNumber(row[measureAt]) ?? 0);
  }
  if (groups.size > MOST_SERIES) return null;
  return {
    xs: times.map((time) => timeText(time, grain)),
    series: [...groups].map(([name, byTime]) => ({
      name,
      values: times.map((time) => byTime.get(time) ?? null),
    })),
  };
}

function Result({ answer, snapshot }: { answer: Answer; snapshot?: KnowledgeSnapshot }) {
  const { t } = useTranslation('project');
  const columnKinds = kinds(answer);
  const grain = answer.spec?.dimensions.find((d) => d.time_grain)?.time_grain;
  const measureAt = columnKinds.indexOf('measure');
  const chart = lineSeries(answer, columnKinds, measureAt, grain);
  // A chart says a long series; the table is the answer when it is short, or when it holds
  // measures the chart does not draw. Either way it can be folded or opened.
  const [table, setTable] = useState(
    () =>
      answer.rows.length <= SMALL_TABLE_ROWS ||
      columnKinds.filter((kind) => kind === 'measure').length > 1,
  );
  // Shares as percentages, the rest as numbers: by what each measure computes.
  const readings = measureReadings(answer, snapshot).map((r) => r ?? 'number');
  if (!answer.rows.length) return <p className="answer-empty">{t('answer.empty')}</p>;

  // One number: say it plainly.
  if (answer.rows.length === 1 && answer.columns.length === 1) {
    const value = toNumber(answer.rows[0][0]);
    return (
      <div className="answer-figure">
        <span className="answer-figure-label">{answer.columns[0]}</span>
        <strong>{value === null ? answer.rows[0][0] : compactKo(value, readings[0])}</strong>
        {value !== null && <small>{fullKo(value, readings[0])}</small>}
      </div>
    );
  }

  const maxOf = columnKinds.map((kind, index) =>
    kind === 'measure' ? Math.max(0, ...answer.rows.map((row) => toNumber(row[index]) ?? 0)) : 0,
  );
  return (
    <>
      {chart && (
        <LineChart
          xs={chart.xs}
          series={chart.series}
          label={answer.columns[measureAt]}
          reading={readings[measureAt]}
        />
      )}
      {chart && (
        <button type="button" className="answer-toggle" onClick={() => setTable((v) => !v)}>
          {table ? t('answer.collapseTable') : t('answer.showTable', { count: answer.rows.length })}
        </button>
      )}
      {(!chart || table) && (
        <div className="answer-table-wrap">
          <table className="answer-table">
            <thead>
              <tr>
                {answer.columns.map((column, index) => (
                  <th key={column} data-kind={columnKinds[index]}>
                    {column}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {answer.rows.map((row, r) => (
                <tr key={r}>
                  {row.map((cell, index) => {
                    const kind = columnKinds[index];
                    const number = kind === 'measure' ? toNumber(cell) : null;
                    return (
                      <td key={index} data-kind={kind}>
                        {kind === 'measure' && number !== null ? (
                          <span className="measure-cell" title={fullKo(number, readings[index])}>
                            {!chart && maxOf[index] > 0 && (
                              <span
                                className="measure-bar"
                                style={{ width: `${Math.max(2, (number / maxOf[index]) * 100)}%` }}
                              />
                            )}
                            <span className="measure-value">
                              {compactKo(number, readings[index])}
                            </span>
                          </span>
                        ) : kind === 'time' ? (
                          timeText(cell, grain)
                        ) : (
                          (cell ?? '—')
                        )}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}

function Step({
  n,
  title,
  note,
  children,
}: {
  n: number;
  title: string;
  note?: string;
  children: ReactNode;
}) {
  return (
    <li className="pipeline-step">
      <span className="pipeline-n" aria-hidden="true">
        {n}
      </span>
      <div>
        <h5>
          {title}
          {note && <small>{note}</small>}
        </h5>
        {children}
      </div>
    </li>
  );
}

function value(v: string | string[]): string {
  return Array.isArray(v) ? v.join(', ') : v;
}

/** How the answer was made, step by step: what was understood, the spec, the SQL, the run. */
function Evidence({ question, onCompare }: { question: Question; onCompare?: () => void }) {
  const { t } = useTranslation('project');
  const answer = question.answer!;
  const [open, setOpen] = useState(false);
  const seconds = (ms: number | undefined) =>
    ms ? t('answer.seconds', { value: (ms / 1000).toFixed(1) }) : '';
  const spec = answer.spec;
  // Answered by a path after the QuerySpec: its own evidence, not the spec that failed.
  const byOther = Boolean(answer.engine && answer.engine !== 'queryspec');
  return (
    <div className="answer-evidence">
      <button type="button" aria-haspopup="dialog" onClick={() => setOpen(true)}>
        <ListTree size={14} aria-hidden="true" />
        {t('evidence.button')}
        <span>
          {byOther
            ? t(answer.engine === 'direct' ? 'paths.summaryDirect' : 'paths.summaryOntop', {
                version: answer.knowledge_version,
              })
            : t('evidence.summary', {
                version: answer.knowledge_version,
                seconds: seconds(answer.elapsed_ms.intent),
              })}
          {answer.elapsed_ms.query
            ? t('evidence.ran', { seconds: seconds(answer.elapsed_ms.query) })
            : ''}
          {answer.scanned_bytes
            ? t('evidence.read', { bytes: formatBytes(answer.scanned_bytes) })
            : ''}
        </span>
      </button>
      <Dialog
        open={open && (Boolean(spec) || byOther)}
        title={t('evidence.title')}
        onClose={() => setOpen(false)}
        className="evidence-dialog"
      >
        {byOther ? (
          <div className="evidence-body">
            <p className="evidence-question">{question.question}</p>
            <ol className="pipeline">
              <Step n={1} title={t('paths.before')} note={t('paths.beforeNote')}>
                <Fallthroughs passed={answer.fallthrough ?? []} />
              </Step>
              {answer.source && (
                <Step n={2} title="SPARQL" note={t('ontop.note')}>
                  <pre>{answer.source}</pre>
                </Step>
              )}
              <Step
                n={answer.source ? 3 : 2}
                title={answer.engine === 'direct' ? t('paths.directSql') : t('ontop.sql')}
                note={answer.engine === 'direct' ? t('paths.directNote') : undefined}
              >
                <SqlView sql={answer.sql} />
              </Step>
              <Step
                n={answer.source ? 4 : 3}
                title={t('evidence.run')}
                note={t('evidence.runNote')}
              >
                <p className="pipeline-run">
                  {t('evidence.rows', { count: answer.rows.length })}
                  {answer.scanned_bytes
                    ? t('evidence.read', { bytes: formatBytes(answer.scanned_bytes) })
                    : ''}
                </p>
              </Step>
            </ol>
          </div>
        ) : (
          spec && (
            <div className="evidence-body">
              <p className="evidence-question">{question.question}</p>
              <ol className="pipeline">
                <Step
                  n={1}
                  title={t('evidence.intent')}
                  note={t('evidence.intentNote', { engine: answer.spec_engine || 'llm' })}
                >
                  <dl className="intent">
                    <dt>{t('evidence.measures')}</dt>
                    <dd>
                      {spec.measures.map((m) => (
                        <span key={m.label} className="intent-chip">
                          {m.label}
                          {m.metric && <code>{m.metric.split('.').slice(-1)[0]}</code>}
                          {m.divide_by && <code>÷ {m.divide_by.split('.').slice(-1)[0]}</code>}
                        </span>
                      ))}
                    </dd>
                    {spec.dimensions.length > 0 && (
                      <>
                        <dt>{t('evidence.dimensions')}</dt>
                        <dd>
                          {spec.dimensions.map((d) => (
                            <span key={d.label} className="intent-chip">
                              {d.label}
                              <code>
                                {d.column}
                                {d.time_grain ? ` · ${d.time_grain}` : ''}
                              </code>
                            </span>
                          ))}
                        </dd>
                      </>
                    )}
                    {(spec.filters ?? []).length > 0 && (
                      <>
                        <dt>{t('evidence.filters')}</dt>
                        <dd>
                          {spec.filters!.map((f) => (
                            <span key={`${f.column}${f.op}`} className="intent-chip">
                              <code>
                                {f.column} {f.op} {value(f.value)}
                              </code>
                            </span>
                          ))}
                        </dd>
                      </>
                    )}
                    {spec.period && (
                      <>
                        <dt>{t('evidence.period')}</dt>
                        <dd>
                          {spec.period.start} ~ {spec.period.end}
                        </dd>
                      </>
                    )}
                    {(spec.used_terms ?? []).length > 0 && (
                      <>
                        <dt>{t('evidence.usedTerms')}</dt>
                        <dd>
                          {spec.used_terms!.map((term) => (
                            <span key={term} className="intent-term">
                              #{term}
                            </span>
                          ))}
                        </dd>
                      </>
                    )}
                    {spec.reason && (
                      <>
                        <dt>{t('evidence.assumption')}</dt>
                        <dd>{spec.reason}</dd>
                      </>
                    )}
                  </dl>
                </Step>
                <Step n={2} title="QuerySpec" note={t('evidence.specNote')}>
                  <details className="pipeline-json">
                    <summary>{t('evidence.json')}</summary>
                    <pre>{JSON.stringify(spec, null, 2)}</pre>
                  </details>
                </Step>
                <Step n={3} title={t('evidence.compile')} note={t('evidence.compileNote')}>
                  <SqlView sql={answer.sql} />
                </Step>
                <Step n={4} title={t('evidence.run')} note={t('evidence.runNote')}>
                  <p className="pipeline-run">
                    {t('evidence.rows', { count: answer.rows.length })} ·{' '}
                    {seconds(answer.elapsed_ms.query)}
                    {answer.scanned_bytes
                      ? t('evidence.read', { bytes: formatBytes(answer.scanned_bytes) })
                      : ''}
                  </p>
                </Step>
                <OntopStep question={question} onCompare={onCompare} />
              </ol>
            </div>
          )
        )}
      </Dialog>
    </div>
  );
}

/** The other engine on the same question: SPARQL over the mapping, SQL by Ontop. */
export function OntopStep({ question, onCompare }: { question: Question; onCompare?: () => void }) {
  const { t } = useTranslation('project');
  const run = question.ontop;
  return (
    <li className="pipeline-step pipeline-ontop">
      <span className="pipeline-n" aria-hidden="true">
        ⇄
      </span>
      <div>
        <h5>
          {t('ontop.title')}
          <small>{t('ontop.note')}</small>
        </h5>
        {!run ? (
          <button type="button" className="button button-secondary" onClick={onCompare}>
            {t('ontop.try')}
          </button>
        ) : run.status === 'running' ? (
          <p className="answer-waiting">
            <Loader2 size={14} className="spin" aria-hidden="true" />
            {t('ontop.running')}
          </p>
        ) : (
          <div className="ontop-result">
            <p className="ontop-verdict" data-same={String(run.same_as_answer)}>
              {run.status !== 'answered'
                ? t('ontop.failed', { message: jobError(run.message) })
                : run.same_as_answer
                  ? t('ontop.same', {
                      count: run.rows.length,
                      seconds: (run.elapsed_ms / 1000).toFixed(1),
                    })
                  : run.same_as_answer === null
                    ? t('ontop.notCompared', { count: run.rows.length })
                    : t('ontop.different', { count: run.rows.length })}
            </p>
            {run.sparql && (
              <details className="pipeline-json">
                <summary>SPARQL</summary>
                <pre>{run.sparql}</pre>
              </details>
            )}
            {run.sql && (
              <details className="pipeline-json">
                <summary>{t('ontop.sql')}</summary>
                <pre>{run.sql}</pre>
              </details>
            )}
            {run.status === 'answered' && !run.same_as_answer && run.rows.length > 0 && (
              <details className="pipeline-json" open>
                <summary>{t('ontop.result')}</summary>
                <pre>
                  {[run.columns.join('\t'), ...run.rows.slice(0, 10).map((r) => r.join('\t'))].join(
                    '\n',
                  )}
                </pre>
              </details>
            )}
          </div>
        )}
      </div>
    </li>
  );
}

/** A step held this long is said with what makes it long. */
const SLOW_STEP_SECONDS = 15;

function Waiting({
  since,
  label,
  stage,
  step,
}: {
  since: string;
  label?: string;
  stage?: Question['stage'];
  step?: Question['step'];
}) {
  const { t } = useTranslation('project');
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  // When the step now said began, as this screen saw it change.
  const current = `${stage ?? ''}/${step ?? ''}`;
  const [seen, setSeen] = useState({ step: current, at: now });
  if (seen.step !== current) setSeen({ step: current, at: now });
  const elapsed = Math.max(0, Math.round((now - new Date(since).getTime()) / 1000));
  const slow = (now - seen.at) / 1000 >= SLOW_STEP_SECONDS;
  return (
    <p className="answer-waiting" role="status">
      <Loader2 size={15} className="spin" aria-hidden="true" />
      {sayStep(t, stage, step, slow, label)} · {t('answer.seconds', { value: elapsed })}
    </p>
  );
}

/** What the question is doing now, from the path and step the answer reported. */
function sayStep(
  t: (key: never) => string,
  stage: Question['stage'],
  step: Question['step'],
  slow: boolean,
  label: string | undefined,
): string {
  const say = (key: string) => t(key as never);
  if (step === 'review') return say('answer.step.review');
  if (stage === 'ontop') return say('paths.tryingOntop');
  if (stage === 'direct') return say('paths.tryingDirect');
  if (step === 'query') return say(slow ? 'answer.step.querySlow' : 'answer.step.query');
  if (step === 'retry') return say('answer.step.retry');
  // Asked, or reading the question: the tables and figures it needs are being chosen.
  return label ?? say(slow ? 'answer.step.interpretSlow' : 'answer.step.interpret');
}

/** Which path answered, when it was not the QuerySpec: SQL the model wrote is said as such. */
function AnsweredBy({ answer }: { answer: Answer }) {
  const { t } = useTranslation('project');
  const engine = answer.engine ?? 'queryspec';
  // The answer shown was itself doubted by its reading: it stands for want of another.
  const doubt = answer.fallthrough?.find((f) => f.kind === 'doubted' && f.engine === engine);
  const doubted = doubt && (
    <p className="answer-engine" data-engine="direct">
      <AlertTriangle size={14} aria-hidden="true" />
      <span>{t('paths.doubtedKept', { problem: doubt.reason })}</span>
    </p>
  );
  if (engine === 'queryspec') return doubted || null;
  const direct = engine === 'direct';
  return (
    <>
      <p className="answer-engine" data-engine={engine}>
        {direct ? (
          <AlertTriangle size={14} aria-hidden="true" />
        ) : (
          <Route size={14} aria-hidden="true" />
        )}
        <span>{direct ? t('paths.byDirect') : t('paths.byOntop')}</span>
      </p>
      {doubted}
    </>
  );
}

/**
 * An answer another path gave, confirmed by its person as an example to learn from:
 * asked after its evidence is read, so it sits under the evidence.
 */
function VerifyAnswer({
  answer,
  verified,
  onVerify,
}: {
  answer: Answer;
  verified: boolean;
  onVerify?: () => void;
}) {
  const { t } = useTranslation('project');
  if (!answer.engine || answer.engine === 'queryspec') return null;
  if (verified) {
    return (
      <p className="answer-verify-line">
        <small className="answer-verified">
          <Check size={13} aria-hidden="true" />
          {t('paths.verified')}
        </small>
      </p>
    );
  }
  if (!onVerify) return null;
  return (
    <p className="answer-verify-line">
      <button type="button" className="answer-verify" onClick={onVerify}>
        {t('paths.verify')}
      </button>
    </p>
  );
}

/** The paths that did not answer, and why. */
function Fallthroughs({ passed }: { passed: Fallthrough[] }) {
  const { t } = useTranslation('project');
  return (
    <ul className="answer-fallthrough">
      {passed.map((f) => (
        <li key={f.engine}>
          <strong>{t(`paths.engine.${f.engine}`)}</strong>
          <span>
            {t(`paths.kind.${f.kind}`, { defaultValue: f.kind })}
            {f.shape ? ` · ${f.shape}` : ''}
          </span>
          {f.reason && <small>{f.reason}</small>}
        </li>
      ))}
    </ul>
  );
}

function DiscussButton({ onDiscuss }: { onDiscuss: (seed?: string) => void }) {
  const { t } = useTranslation('project');
  return (
    <button type="button" className="answer-discuss" onClick={() => onDiscuss()}>
      <Sparkles size={13} aria-hidden="true" />
      {t('answer.discuss')}
    </button>
  );
}

/** What the project's documents say about the answer's words and instances, quoted. */
function DocumentsSay({ evidence }: { evidence: DocumentEvidence[] }) {
  const { t } = useTranslation('project');
  if (!evidence.length) return null;
  return (
    <section className="answer-documents" aria-label={t('answer.documentsSay')}>
      <h4>
        <FileText size={13} aria-hidden="true" />
        {t('answer.documentsSay')}
      </h4>
      <ul>
        {evidence.map((item) => (
          <li key={`${item.document_id}:${item.text}`}>
            <p>
              <span className="answer-documents-kind">
                {t(`answer.statementKind.${item.kind}`)}
              </span>
              {item.about && <strong>{item.about}</strong>}
              {item.text}
            </p>
            <blockquote>{item.quote}</blockquote>
            <small>
              {t('answer.documentAt', { document: item.document, segment: item.segment + 1 })}
            </small>
          </li>
        ))}
      </ul>
    </section>
  );
}

export function AnswerCard({
  question,
  canReply = false,
  replying = false,
  replyFailed = false,
  onReply,
  onRemember,
  onCompare,
  onVerify,
  onOpenKnowledge,
  onDiscuss,
  suggestions = [],
  onAsk,
  snapshot,
}: {
  question: Question;
  canReply?: boolean;
  /** The last reply to this question failed. */
  replyFailed?: boolean;
  replying?: boolean;
  onReply?: (reply: ClarifyReply) => void;
  onRemember?: (assumption: number) => void;
  onCompare?: () => void;
  /** An editor confirms an answer a later path gave: it becomes an example. */
  onVerify?: () => void;
  onOpenKnowledge?: () => void;
  /** Opens the knowledge steward on this answer, with words to start from. */
  onDiscuss?: (seed?: string) => void;
  /** Questions the knowledge can answer, offered under a reply to a greeting. */
  suggestions?: string[];
  /** Asks one of them. */
  onAsk?: (question: string) => void;
  /** The knowledge: what a ratio's parts count (metrics, concepts), for how it reads. */
  snapshot?: KnowledgeSnapshot;
}) {
  const { t } = useTranslation('project');
  const { t: tn } = useTranslation('notes');
  const assumed = question.answer?.spec?.assumed_terms ?? [];
  const answer = question.answer;
  // Each note said in the reader's language.
  const assumptions = (answer?.notes ?? []).map((note) => sayNote(tn, note));
  const asking = question.status === 'needs_clarification' || question.status === 'clarified';
  // A question asked again after a reply shows once: the reply above already holds it.
  const repeated = Boolean(question.term_answer);
  return (
    <article className="qa" aria-label={question.question}>
      {!repeated && <p className="qa-question">{question.question}</p>}
      {question.knowledge_added && (
        <button type="button" className="knowledge-added" onClick={onOpenKnowledge}>
          <BookPlus size={15} aria-hidden="true" />
          <span>
            {question.knowledge_added.change_id ? t('answer.learnedTerm') : t('answer.added')} ·{' '}
            <strong>{question.knowledge_added.term}</strong> {question.knowledge_added.meaning}
          </span>
          <small>
            {question.knowledge_added.change_id
              ? t('answer.awaitingReview')
              : t('answer.addedVersion', { version: question.knowledge_added.version ?? '' })}
          </small>
        </button>
      )}
      {question.applied_answer && (
        <p className="knowledge-added applied-answer">
          <MessageSquareReply size={15} aria-hidden="true" />
          <span>
            {t('answer.appliedAnswer')} · <strong>{question.applied_answer.term}</strong>{' '}
            {question.applied_answer.meaning}
          </span>
          <small>{t('answer.appliedAnswerNote')}</small>
        </p>
      )}
      <div className="qa-answer" data-status={question.status}>
        {question.status === 'running' ? (
          <Waiting
            since={question.asked_at}
            label={repeated ? t('answer.relearning') : undefined}
            stage={question.stage}
            step={question.step}
          />
        ) : asking ? (
          <ClarifyCard
            question={question}
            canReply={canReply}
            busy={replying}
            failed={replyFailed}
            onReply={(reply) => onReply?.(reply)}
          />
        ) : question.status === 'answered' && answer ? (
          <>
            <AnsweredBy answer={answer} />
            <Result answer={answer} snapshot={snapshot} />
            {assumptions.length > 0 && (
              <ul className="answer-notes">
                {assumptions.map((note) => (
                  <li key={note}>
                    <Info size={13} aria-hidden="true" />
                    {note}
                  </li>
                ))}
              </ul>
            )}
            {assumed.length > 0 && (
              <ul className="answer-assumed">
                {assumed.map((item, index) => {
                  const done = question.remembered?.includes(index);
                  return (
                    <li key={item.term}>
                      <span>
                        <Trans
                          t={t}
                          i18nKey="answer.assumedRead"
                          values={{ term: item.term, meaning: item.meaning }}
                          components={[<strong key="term" />]}
                        />
                      </span>
                      {done ? (
                        <small>{t('answer.saved')}</small>
                      ) : (
                        <span className="answer-assumed-actions">
                          {canReply && (
                            <button type="button" onClick={() => onRemember?.(index)}>
                              {t('answer.remember')}
                            </button>
                          )}
                          {onDiscuss && (
                            <button
                              type="button"
                              className="answer-assumed-other"
                              onClick={() =>
                                onDiscuss(t('answer.discussSeed', { term: item.term }))
                              }
                            >
                              {t('answer.seeDifferently')}
                            </button>
                          )}
                        </span>
                      )}
                    </li>
                  );
                })}
              </ul>
            )}
            <DocumentsSay evidence={answer.evidence ?? []} />
            <Evidence question={question} onCompare={onCompare} />
            <VerifyAnswer
              answer={answer}
              verified={Boolean(question.verified_id)}
              onVerify={onVerify}
            />
            {onDiscuss && <DiscussButton onDiscuss={onDiscuss} />}
          </>
        ) : question.status === 'chat' ? (
          // Not a question about the data: a reply, and what it could ask instead.
          <div className="answer-chat">
            <p>{answer?.message}</p>
            {suggestions.length > 0 && onAsk && (
              <div className="answer-suggestions">
                {suggestions.map((suggestion) => (
                  <button key={suggestion} type="button" onClick={() => onAsk(suggestion)}>
                    {suggestion}
                  </button>
                ))}
              </div>
            )}
          </div>
        ) : (
          <>
            <p className="answer-problem">
              <AlertTriangle size={15} aria-hidden="true" />
              {question.status === 'not_answerable'
                ? question.error || t('answer.cannotAnswer')
                : t('answer.failed', { error: jobError(question.error) })}
            </p>
            {question.status === 'failed' && onAsk && (
              <button
                type="button"
                className="answer-ask-again"
                onClick={() => onAsk(question.question)}
              >
                <RotateCcw size={13} aria-hidden="true" />
                {t('answer.askAgain')}
              </button>
            )}
            {(answer?.fallthrough ?? []).length > 1 && (
              <Fallthroughs passed={answer!.fallthrough!} />
            )}
          </>
        )}
        {onDiscuss &&
          question.status !== 'answered' &&
          question.status !== 'chat' &&
          !asking &&
          question.status !== 'running' && <DiscussButton onDiscuss={onDiscuss} />}
      </div>
    </article>
  );
}
