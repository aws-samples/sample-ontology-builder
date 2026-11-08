import { relatedRecordsPopulation } from '../../lib/answer-population';
import { AnswerPopulation } from './AnswerPopulation';
import { AnswerWordingProject, useAnswerWording } from './AnswerWording';
import {
  AlertTriangle,
  BookPlus,
  Check,
  ChevronDown,
  CircleStop,
  ListTree,
  Info,
  Loader2,
  LockKeyhole,
  MessageSquareReply,
  PanelRightOpen,
  RotateCcw,
  Route,
  Sparkles,
  FileText,
  CalendarRange,
} from 'lucide-react';
import {
  useContext,
  useId,
  useLayoutEffect,
  useState,
  type CSSProperties,
  type ReactNode,
} from 'react';
import { Trans, useTranslation } from 'react-i18next';
import { Dialog } from '../../components/Dialog';
import { pickText, textForms } from '../../lib/display-text';
import { ModelMarkdown } from '../../components/ModelMarkdown';
import { AgentResponse } from './AgentResponse';
import { locale } from '../../i18n';
import type { AgentTurn } from '../../lib/agentChat';
import type { LiveTurn } from '../../lib/agentProgress';
import { SqlView } from '../../components/SqlView';
import { formatBytes } from '../../lib/analyses';
import { answerTrend } from '../../lib/answer-trend';
import { answerColumns, cellText, figure, type ColumnFormat } from '../../lib/answer-columns';
import { compactKo } from '../../lib/format';
import {
  KNOWLEDGE_LANGUAGES,
  type KnowledgeLanguage,
  type KnowledgeSnapshot,
} from '../../lib/knowledge';
import { AnswerNotes } from './AnswerNotes';
import { AnswerReason } from './AnswerReason';
import type {
  Answer,
  ClarifyReply,
  DocumentEvidence,
  Fallthrough,
  Question,
} from '../../lib/questions';
import { ClarifyCard } from './ClarifyCard';
import { ChoiceLocation } from './ChoiceLocation';
import { HistoryRecord } from './ConversationActivity';
import { isPendingClarification } from './clarification-batch';
import { RevealWords } from './RevealWords';
import { revealedAfterMs } from '../../lib/reveal-words';
import { QuestionProgress } from './QuestionProgress';
import { ResultTable } from './ResultTable';
import { TrendChart } from './TrendChart';
import './trend.css';
import './answer-chat.css';
import './answer-process.css';
import '../../components/popup-scroll.css';
import { useGrownOnce } from '../../lib/grown-once';
import { jobError } from '../../lib/jobs';
import { withheldReason } from '../../lib/questions';
import { SaveReference } from '../evaluation/SaveReference';
import { DocumentAnswerCard } from './DocumentAnswerCard';
import { documentReferences, type DocumentReferenceSelection } from './document-references';
import { sayNote, sayNoteText, type Note } from '../../lib/notes';
import { serverMessage } from '../../lib/server-messages';
import { sayRefusal, type HostRefusal } from '../../lib/refusals';
import { RefineTimeQuestion } from './RefineTimeQuestion';
import { currentAnswerDoubt, outcomeOfAnswer } from '../../lib/answer-quality';
import { questionLabels } from './question-labels';

/** Rows few enough that the table is the answer even under a chart. */
const SMALL_TABLE_ROWS = 12;

/**
 * A few measures of one row, as figures side by side. Read the same way (all counts or
 * amounts, or all shares), they share one scale: a bar under each says how big it is
 * beside the others, and two are said as one of the other.
 */
function Figures({ answer, formats }: { answer: Answer; formats: ColumnFormat[] }) {
  const { t } = useTranslation('project');
  const values = answer.rows[0].map((value, i) => figure(value, formats[i]));
  const short = answer.rows[0].map((value, i) => cellText(value, formats[i]));
  const full = answer.rows[0].map((value, i) => cellText(value, formats[i], true));
  const alike = formats.every((f) => f.reading === formats[0].reading);
  const most = Math.max(0, ...values.map((v) => v ?? 0));
  const scaled = alike && most > 0 && values.every((v) => v !== null && v >= 0);
  const [a, b] = values;
  const pair =
    scaled && values.length === 2 && a !== null && b !== null && a > 0 && b > 0
      ? a >= b
        ? { part: answer.columns[1], whole: answer.columns[0], share: b / a }
        : { part: answer.columns[0], whole: answer.columns[1], share: a / b }
      : null;
  return (
    <div className="answer-figures-box">
      <div className="answer-figures" data-count={values.length}>
        {answer.columns.map((column, i) => (
          <div key={column} className="answer-figure" style={{ ['--i' as string]: i }}>
            <span className="answer-figure-label">{column}</span>
            <strong>{short[i]}</strong>
            {values[i] !== null && full[i] !== short[i] && <small>{full[i]}</small>}
            {scaled && (
              <span className="answer-figure-scale" aria-hidden="true">
                <span style={{ width: `${((values[i] ?? 0) / most) * 100}%` }} />
              </span>
            )}
          </div>
        ))}
      </div>
      {pair && (
        <p className="answer-figures-relation">
          {t('answer.shareOf', {
            part: pair.part,
            whole: pair.whole,
            share: compactKo(pair.share, 'percent'),
          })}
        </p>
      )}
    </div>
  );
}

function ReviewDetails({ active, children }: { active: boolean; children: ReactNode }) {
  const { t } = useTranslation('project');
  if (!active) return children;
  return (
    <details className="answer-review-details">
      <summary>
        <Info size={14} aria-hidden="true" />
        <span>{t('answer.reviewDetails')}</span>
        <ChevronDown size={13} aria-hidden="true" />
      </summary>
      <div className="answer-review-details-body">{children}</div>
    </details>
  );
}

/** The host's recorded recount period, never inferred from a figure or explanation. */
function recountNote(answer: Answer): Note | undefined {
  const recorded = (note: Note) =>
    typeof note.params.start === 'string' &&
    Boolean(note.params.start.trim()) &&
    typeof note.params.end === 'string' &&
    Boolean(note.params.end.trim());
  return (
    answer.notes.find((note) => note.code === 'period.counted_to_data' && recorded(note)) ??
    answer.notes.find((note) => note.code === 'period.data_clock' && recorded(note))
  );
}

export function CalculationResult({
  answer,
  snapshot,
}: {
  answer: Answer;
  snapshot?: KnowledgeSnapshot;
}) {
  const { t } = useTranslation('project');
  // What each column is, from the spec, the knowledge and the engine: never from its values.
  const formats = answerColumns(answer, snapshot);
  const measureAt = formats.findIndex((f) => f.kind === 'measure');
  const chart = answerTrend(answer, formats, measureAt);
  // A chart says a long series; the table is the answer when it is short, or when it holds
  // measures the chart does not draw. Either way it can be folded or opened.
  const [table, setTable] = useState(
    () =>
      answer.rows.length <= SMALL_TABLE_ROWS ||
      formats.filter((f) => f.kind === 'measure').length > 1,
  );
  // Drawn grown once in this tab: the thread read again does not grow its bars again.
  const grown = useGrownOnce(`card-data:${answer.question}:${answer.sql ?? ''}`);
  if (outcomeOfAnswer(answer) === 'unconfirmed' && !answer.rows.length)
    return (
      <p className="answer-empty" data-quality="unconfirmed">
        {t('answer.unconfirmedEmpty')}
      </p>
    );
  // A zero aggregate over unloaded days is not zero activity. The availability notice
  // carries this result; its SQL and exact stored rows remain available in the desk.
  if (
    answer.notes.some((note) => ['period.no_data', 'period.no_data_before'].includes(note.code)) &&
    !recountNote(answer) &&
    answer.rows.every((row) => row.every((value) => value === null || Number(value) === 0))
  )
    return null;
  if (!answer.rows.length)
    return relatedRecordsPopulation(answer) ? null : (
      <p className="answer-empty">{t('answer.empty')}</p>
    );

  // Add the exact value only when the large figure abbreviates or rounds it.
  if (answer.rows.length === 1 && answer.columns.length === 1) {
    const [value] = answer.rows[0];
    const short = cellText(value, formats[0]);
    const full = cellText(value, formats[0], true);
    return (
      <div className="answer-figure">
        <span className="answer-figure-label">{answer.columns[0]}</span>
        <strong>{short}</strong>
        {figure(value, formats[0]) !== null && full !== short && <small>{full}</small>}
      </div>
    );
  }

  // One row of a few measures and nothing else (표준 AU and 사업 AU): figures side by side,
  // not a table of one row whose every bar is full.
  if (
    answer.rows.length === 1 &&
    answer.columns.length >= 2 &&
    answer.columns.length <= 4 &&
    formats.every((f) => f.kind === 'measure' && f.numeric)
  ) {
    return <Figures answer={answer} formats={formats} />;
  }

  return (
    <>
      {chart && (
        <TrendChart
          xs={chart.xs}
          series={chart.series}
          label={answer.columns[measureAt]}
          reading={formats[measureAt].reading}
        />
      )}
      {chart && (
        <button type="button" className="answer-toggle" onClick={() => setTable((v) => !v)}>
          {table ? t('answer.collapseTable') : t('answer.showTable', { count: answer.rows.length })}
        </button>
      )}
      {(!chart || table) && (
        <ResultTable
          className="answer-table-wrap"
          answer={answer}
          formats={formats}
          full={false}
          bars={!chart}
          grown={grown}
        />
      )}
    </>
  );
}

export function CalculationAvailability({ answer }: { answer: Answer }) {
  const { t } = useTranslation('notes');
  const recounted = recountNote(answer);
  const notes = answer.notes.filter((note) =>
    ['period.no_data', 'period.no_data_before', 'period.covered_until'].includes(note.code),
  );
  if (recounted) notes.push(recounted);
  if (!notes.length) return null;
  return (
    <div className="answer-availability">
      <CalendarRange size={16} aria-hidden="true" />
      <div>
        {notes.map((note, index) => (
          <p key={index}>{sayNote(t, note)}</p>
        ))}
      </div>
    </div>
  );
}

function Step({
  n,
  title,
  note,
  children,
  defaultOpen = false,
}: {
  n: number;
  title: string;
  note?: string;
  children: ReactNode;
  defaultOpen?: boolean;
}) {
  return (
    <li className="pipeline-step">
      <details className="process-step" open={defaultOpen || undefined}>
        <summary>
          <span className="pipeline-n" aria-hidden="true">
            {String(n).padStart(2, '0')}
          </span>
          <span className="process-step-label">
            <strong>{title}</strong>
            {note && <small>{note}</small>}
          </span>
          <ChevronDown size={16} className="process-step-chevron" aria-hidden="true" />
        </summary>
        <div className="process-step-body">{children}</div>
      </details>
    </li>
  );
}

function value(v: string | string[]): string {
  return Array.isArray(v) ? v.join(', ') : v;
}

function EvidenceFacts({ answer }: { answer: Answer }) {
  const { t } = useTranslation('project');
  const seconds = (ms: number) => t('answer.seconds', { value: (ms / 1000).toFixed(1) });
  const engine =
    answer.engine === 'direct' ? 'direct' : answer.engine === 'ontop' ? 'ontop' : 'queryspec';
  return (
    <>
      <div className="process-context">
        <span>
          <Route size={13} aria-hidden="true" />
          {engine === 'queryspec' ? 'QuerySpec → SQL' : t(`paths.engine.${engine}`)}
        </span>
        <span>{t('evidence.version', { version: answer.knowledge_version })}</span>
      </div>
      <dl className="evidence-facts">
        {answer.elapsed_ms.intent != null && (
          <div>
            <dt>{t('evidence.interpretTime')}</dt>
            <dd>{seconds(answer.elapsed_ms.intent)}</dd>
          </div>
        )}
        {answer.elapsed_ms.query != null && (
          <div>
            <dt>{t('evidence.queryTime')}</dt>
            <dd>{seconds(answer.elapsed_ms.query)}</dd>
          </div>
        )}
        <div>
          <dt>{t('evidence.returnedRows')}</dt>
          <dd>{t('evidence.rows', { count: answer.rows.length })}</dd>
        </div>
        {answer.scanned_bytes != null && (
          <div>
            <dt>{t('evidence.scanned')}</dt>
            <dd>{formatBytes(answer.scanned_bytes)}</dd>
          </div>
        )}
      </dl>
    </>
  );
}

/** How the answer was made, step by step: what was understood, the spec, the SQL, the run. */
function Evidence({ question, onCompare }: { question: Question; onCompare?: () => void }) {
  const { t } = useTranslation('project');
  const answer = question.answer!;
  const [open, setOpen] = useState(false);
  const seconds = (ms: number | undefined) =>
    ms != null ? t('answer.seconds', { value: (ms / 1000).toFixed(1) }) : '';
  const spec = answer.spec;
  // Answered by a path after the QuerySpec: its own evidence, not the spec that failed.
  const byOther = Boolean(answer.engine && answer.engine !== 'queryspec');
  return (
    <div className="answer-evidence">
      <button type="button" aria-haspopup="dialog" onClick={() => setOpen(true)}>
        <ListTree size={14} aria-hidden="true" />
        <strong className="answer-evidence-label">{t('evidence.button')}</strong>
      </button>
      <Dialog
        open={open && (Boolean(spec) || byOther)}
        title={t('evidence.title')}
        onClose={() => setOpen(false)}
        className="evidence-dialog"
      >
        {byOther ? (
          <div className="evidence-body">
            <div className="evidence-overview">
              <p className="evidence-question" title={question.question}>
                {question.question}
              </p>
              <EvidenceFacts answer={answer} />
            </div>
            <ol className="pipeline" tabIndex={0} aria-label={t('evidence.stages')}>
              <Step n={1} title={t('paths.before')} note={t('paths.beforeNote')} defaultOpen>
                <Fallthroughs
                  passed={answer.fallthrough ?? []}
                  answer={answer}
                  error={question.error}
                />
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
                title={t('evidence.readableRun')}
                note={t('evidence.runNote')}
                defaultOpen
              >
                <p className="pipeline-run">
                  <strong>{t('evidence.rows', { count: answer.rows.length })}</strong>
                  {answer.scanned_bytes != null
                    ? t('evidence.read', { bytes: formatBytes(answer.scanned_bytes) })
                    : ''}
                </p>
              </Step>
            </ol>
          </div>
        ) : (
          spec && (
            <div className="evidence-body">
              <div className="evidence-overview">
                <p className="evidence-question" title={question.question}>
                  {question.question}
                </p>
                <EvidenceFacts answer={answer} />
              </div>
              <ol className="pipeline" tabIndex={0} aria-label={t('evidence.stages')}>
                <Step
                  n={1}
                  title={t('evidence.readableIntent')}
                  note={t('evidence.readableIntentNote')}
                  defaultOpen
                >
                  <dl className="intent">
                    <dt>{t('evidence.measures')}</dt>
                    <dd>
                      {spec.measures.map((m) => (
                        <span key={m.label} className="intent-chip" title={m.metric ?? undefined}>
                          {m.label}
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
                        <dt>{t('evidence.interpretedPeriod')}</dt>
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
                <Step
                  n={2}
                  title={t('evidence.readableSpec')}
                  note={t('evidence.readableSpecNote')}
                >
                  <pre aria-label="QuerySpec JSON">{JSON.stringify(spec, null, 2)}</pre>
                </Step>
                <Step n={3} title={t('evidence.readableSql')} note={t('evidence.readableSqlNote')}>
                  <SqlView sql={answer.sql} />
                </Step>
                <Step
                  n={4}
                  title={t('evidence.readableRun')}
                  note={t('evidence.runNote')}
                  defaultOpen
                >
                  <p className="pipeline-run">
                    <strong>{t('evidence.rows', { count: answer.rows.length })}</strong> ·{' '}
                    {seconds(answer.elapsed_ms.query)}
                    {answer.scanned_bytes != null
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
    <Step n={5} title={t('ontop.title')} note={t('ontop.note')} defaultOpen={Boolean(run)}>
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
    </Step>
  );
}

/** Which path answered, when it was not the QuerySpec: SQL the model wrote is said as such. */
function AnsweredBy({ answer }: { answer: Answer }) {
  const { t } = useTranslation('project');
  const engine = answer.engine ?? 'queryspec';
  // The answer shown was itself doubted by its reading: it stands for want of another.
  const doubt = currentAnswerDoubt(answer);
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
function Fallthroughs({
  passed,
  answer,
  error,
}: {
  passed: Fallthrough[];
  answer: Answer;
  error: string;
}) {
  const { t } = useTranslation('project');
  const { t: tn } = useTranslation('notes');
  const { t: tr } = useTranslation('refusals');
  const refusal = sayRefusal(tr, answer.refusal);
  return (
    <ul className="answer-fallthrough">
      {passed.map((f) => (
        <li key={f.engine}>
          <strong>{t(`paths.engine.${f.engine}`)}</strong>
          <span>
            {t(`paths.kind.${f.kind}`, { defaultValue: f.kind })}
            {f.shape ? ` · ${f.shape}` : ''}
          </span>
          {/* An attempt whose words a later path's SQL contradicts is said neutrally. */}
          {f.shown ? (
            <small>{sayNote(tn, f.shown)}</small>
          ) : (
            f.reason && (
              <small>
                {refusal &&
                f.code === answer.refusal?.code &&
                (f.reason === answer.message || f.reason === error)
                  ? refusal
                  : jobError(sayNoteText(tn, f.reason, answer.notes))}
              </small>
            )
          )}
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
        {evidence.map((item) => {
          // Evidence.text is an analysis explanation, not the verbatim source quote. Its
          // words prepared with the analysis in the reader's language come first (kept, not
          // asked: display-text.pickText); else its own, whose language only an
          // unambiguous script tells (Latin text and Han characters alone do not).
          const kept = pickText({ description: item.text, forms: textForms(item.texts) });
          const text = kept.description;
          const language =
            kept.state === 'ready' &&
            KNOWLEDGE_LANGUAGES.includes(kept.language as KnowledgeLanguage)
              ? (kept.language as KnowledgeLanguage)
              : /[\uac00-\ud7a3]/.test(item.text)
                ? 'ko'
                : /[\u3040-\u30ff]/.test(item.text)
                  ? 'ja'
                  : undefined;
          const explanationLabel = language
            ? t('answer.analysisExplanationIn', {
                language: t(`languages.${language}`, { ns: 'knowledge' }),
              })
            : t('answer.analysisExplanation');
          return (
            <li key={`${item.document_id}:${item.text}`}>
              <p>
                <span className="answer-documents-kind">
                  {t(`answer.statementKind.${item.kind}`)}
                </span>
                {item.about && <strong>{item.about}</strong>}
              </p>
              {item.text && (
                <div className="answer-document-explanation">
                  <small>{explanationLabel}</small>
                  <p lang={language}>{text}</p>
                </div>
              )}
              {item.quote.trim() && (
                <div className="answer-document-quote">
                  <small>{t('answer.documentQuote')}</small>
                  <blockquote>
                    <ModelMarkdown text={item.quote} />
                  </blockquote>
                </div>
              )}
              <small>
                {t('answer.documentAt', { document: item.document, segment: item.segment + 1 })}
              </small>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

/**
 * Whether a reply is a card. One that carries data and what it was counted from is; one on
 * its way (it may yet be words alone), or one in words alone (a greeting's or a chat's
 * reply, a question asked back, a refusal, a failure), is said in the conversation as
 * prose, as a person would.
 */
/** The refusal codes of the plan's own mistake on a question (core/query/answer.py). */
const PLAN_MISTAKES = new Set(['plan.crash', 'plan.render_mismatch']);
const RECORD_SCOPE_REFUSALS = new Set(['records.source_required', 'records.population_unverified']);

export function inCard(question: Question): boolean {
  return question.status === 'answered' && Boolean(question.answer);
}

function AnswerCardContent({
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
  onOpenDesk,
  suggestions = [],
  onAsk,
  snapshot,
  progress,
  agent,
  markdown = false,
  embedded = false,
  draft = '',
  finishing = false,
  choiceHost,
  showAppliedAnswer = true,
  showProgress = true,
  hideAnswer = false,
  hostReply,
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
  /** Opens the answer on the desk: its data, what to ask next, what it was counted from. */
  onOpenDesk?: () => void;
  /** Questions the knowledge can answer, offered under a reply to a greeting. */
  suggestions?: string[];
  /** Asks one of them. */
  onAsk?: (question: string) => void;
  /** The knowledge: what a ratio's parts count (metrics, concepts), for how it reads. */
  snapshot?: KnowledgeSnapshot;
  progress?: ReactNode;
  /** One model response surface shared by its streamed drafts and final answer. */
  agent?: {
    turn: AgentTurn;
    live?: LiveTurn;
    mode?: 'all' | 'preface' | 'answer';
    prefaceThrough?: number;
  };
  /** Its words in words alone are a model's markdown (an agent turn's), drawn as such. */
  markdown?: boolean;
  /** Internal calculations have results, not another bubble from the person. */
  embedded?: boolean;
  /** Public response text currently arriving from the model. */
  draft?: string;
  /** Keep already-public text during the handoff from the completed turn to its answer. */
  finishing?: boolean;
  choiceHost?: HTMLElement | null;
  showAppliedAnswer?: boolean;
  showProgress?: boolean;
  hideAnswer?: boolean;
  /** The completed reply is an exact host notice, already localized for display. */
  hostReply?: string;
}) {
  const { t } = useTranslation('project');
  const { t: tn } = useTranslation('notes');
  const { t: tr } = useTranslation('refusals');
  const documentDialogId = useId();
  const [selectedDocumentId, setSelectedDocumentId] = useState<string | null>(null);
  const [lastDraft, setLastDraft] = useState(draft);
  if (draft && draft !== lastDraft) setLastDraft(draft);
  const shownDraft = draft || (finishing ? lastDraft : '');
  const assumed = question.answer?.spec?.assumed_terms ?? [];
  const answer = question.answer;
  const unconfirmed = Boolean(answer && outcomeOfAnswer(answer) === 'unconfirmed');
  // Each note said in the reader's language.
  const asking = question.status === 'needs_clarification' || question.status === 'clarified';
  // A question asked again after a reply shows once: the reply above already holds it.
  const repeated = Boolean(question.term_answer);
  // A reply seen on its way comes in as it arrives; one already in the conversation when
  // it is opened, or switched to, is simply there.
  const [seenRunning, setSeenRunning] = useState(question.status === 'running');
  if (question.status === 'running' && !seenRunning) setSeenRunning(true);
  const arrived = seenRunning && question.status !== 'running';
  const card = inCard(question);
  // An agent's answer drawn from documents alone: the passages it cites, as a card.
  const passages =
    agent &&
    agent.mode !== 'preface' &&
    question.status === 'chat' &&
    !question.withheld &&
    !question.cancel_requested &&
    !agent.turn.withheld &&
    !agent.turn.cancel_requested &&
    !['failed', 'cancelled'].includes(agent.turn.status) &&
    !question.parts?.length &&
    !agent.turn.question_ids.length
      ? (agent.turn.document_evidence ?? [])
      : [];
  const documents = documentReferences(passages, t('documentAnswer.unnamed'));
  if (selectedDocumentId && !documents.some((document) => document.id === selectedDocumentId))
    setSelectedDocumentId(null);
  const documentSelection: DocumentReferenceSelection = {
    documents,
    selectedId: selectedDocumentId,
    dialogId: documentDialogId,
    onSelect: setSelectedDocumentId,
  };
  // The plan's own mistake (core/query/answer.py _PLAN_CRASHED) is said as what it is, in
  // the reader's language: an internal error, kept with the question.
  const crashed = PLAN_MISTAKES.has(answer?.refusal?.code ?? '');
  const unavailableData =
    question.status === 'not_answerable' &&
    !answer?.refusal &&
    answer?.notes.find((note) => ['period.no_data', 'period.no_data_before'].includes(note.code));
  const diagnostic = jobError(sayNoteText(tn, question.error, answer?.notes ?? []));
  const refusal = sayRefusal(tr, answer?.refusal);
  const problem = RECORD_SCOPE_REFUSALS.has(answer?.refusal?.code ?? '')
    ? t('answer.recordScopeUnverified')
    : unconfirmed && question.status === 'not_answerable'
      ? t('answer.unconfirmedEmpty')
      : crashed
        ? t('answer.internalError')
        : (refusal ??
          (unavailableData
            ? sayNote(tn, unavailableData)
            : question.status === 'not_answerable'
              ? diagnostic || t('answer.cannotAnswer')
              : t('answer.failed', { error: diagnostic })));
  // The words a reply in words alone says: what follows them comes in once they have.
  const words = question.withheld
    ? t(`answer.withheld.${withheldReason(question.withheld)}`)
    : question.status === 'chat'
      ? (hostReply ?? answer?.message ?? '')
      : question.status === 'cancelled'
        ? t('answer.stoppedNote')
        : asking
          ? (answer?.clarification?.question ?? '')
          : problem;
  if (hideAnswer)
    return !repeated && !embedded ? (
      <article className="qa" aria-label={question.question}>
        <p className="qa-question">{question.question}</p>
      </article>
    ) : null;
  return (
    <article className="qa" aria-label={question.question}>
      {!repeated && !embedded && <p className="qa-question">{question.question}</p>}
      {question.knowledge_added && agent?.mode !== 'answer' && (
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
      {showAppliedAnswer && question.applied_answer && (
        <details className="applied-answer-note">
          <summary>
            <MessageSquareReply size={13} aria-hidden="true" />
            <span>{t('answer.appliedAnswer')}</span>
            <ChevronDown size={12} className="applied-answer-chevron" aria-hidden="true" />
          </summary>
          <div className="applied-answer-detail">
            <p>
              <strong>{question.applied_answer.term}</strong> · {question.applied_answer.meaning}
            </p>
            <small>{t('answer.appliedAnswerNote')}</small>
          </div>
        </details>
      )}
      <div
        className={card ? 'qa-answer qa-card' : 'qa-answer'}
        data-status={question.status}
        data-arrived={arrived || undefined}
        data-agent-prose={Boolean(agent) || undefined}
        data-streamed={
          (agent?.mode !== 'preface' && Boolean(lastDraft && words.startsWith(lastDraft))) ||
          undefined
        }
        style={
          arrived && !card && !markdown
            ? ({ '--revealed-after': `${revealedAfterMs(words)}ms` } as CSSProperties)
            : undefined
        }
      >
        {agent &&
          !question.withheld &&
          (question.status === 'running' || question.status === 'chat') && (
            <AgentResponse
              key={`${question.id}:${locale()}`}
              question={question}
              turn={agent.turn}
              live={agent.live}
              mode={agent.mode}
              prefaceThrough={agent.prefaceThrough}
              hostReply={hostReply}
              citations={documentSelection}
            />
          )}
        {!question.withheld && progress}
        {!question.withheld &&
          unconfirmed &&
          ['answered', 'not_answerable'].includes(question.status) && (
            <h3 className="answer-review-title" title={questionLabels(question.question, snapshot)}>
              {questionLabels(question.question, snapshot)}
            </h3>
          )}
        {question.status === 'running' ? (
          <>
            {showProgress && !progress && !agent && (
              <QuestionProgress
                since={question.asked_at}
                label={repeated ? t('answer.relearning') : undefined}
                stage={question.stage}
                step={question.step}
                tried={question.tried}
              />
            )}
            {!agent && shownDraft && !question.withheld && !question.cancel_requested && (
              <div className="answer-chat-text agent-response" aria-busy="true">
                <ModelMarkdown text={shownDraft} animate />
              </div>
            )}
          </>
        ) : question.withheld ? (
          // What it read is beyond the reader's data access now: the question alone.
          <p className="answer-withheld">
            <LockKeyhole size={15} aria-hidden="true" />
            <span>{t(`answer.withheld.${withheldReason(question.withheld)}`)}</span>
          </p>
        ) : asking ? (
          <HistoryRecord
            kind="selection"
            id={question.id}
            label={question.question}
            active={question.status === 'clarified'}
          >
            <ChoiceLocation active={isPendingClarification(question)} host={choiceHost}>
              <ClarifyCard
                snapshot={snapshot}
                question={question}
                canReply={canReply}
                busy={replying}
                failed={replyFailed}
                arrived={arrived}
                onReply={(reply) => onReply?.(reply)}
              />
            </ChoiceLocation>
          </HistoryRecord>
        ) : question.status === 'answered' && answer ? (
          <>
            {unconfirmed ? (
              answer.rows.length > 0 && (
                <p className="answer-quality-note">
                  <Info size={15} aria-hidden="true" />
                  {t('answer.unconfirmed')}
                </p>
              )
            ) : (
              <CalculationAvailability answer={answer} />
            )}
            <AnswerPopulation answer={answer} snapshot={snapshot} />
            <CalculationResult answer={answer} snapshot={snapshot} />
            <ReviewDetails active={unconfirmed}>
              <AnswerReason text={answer.reason_shown ?? ''} />
              {/* What to heed and how it was read come after the answer, not before it. */}
              <AnsweredBy answer={answer} />
              <DocumentsSay evidence={answer.evidence ?? []} />
              {assumed.length > 0 && (
                <details className="answer-term-review">
                  <summary>
                    <BookPlus size={13} aria-hidden="true" />
                    <span>{t('answer.termReview', { count: assumed.length })}</span>
                    <ChevronDown size={12} aria-hidden="true" />
                  </summary>
                  <p className="answer-term-review-help">{t('answer.termReviewHelp')}</p>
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
                </details>
              )}
              <footer className="answer-footer">
                <div className="answer-context" role="group" aria-label={t('answer.information')}>
                  <div className="answer-context-links">
                    <AnswerNotes notes={answer.notes ?? []} />
                    <Evidence question={question} onCompare={onCompare} />
                  </div>
                  <span className="answer-context-version">
                    {t('evidence.version', { version: answer.knowledge_version })}
                  </span>
                </div>
                <VerifyAnswer
                  answer={answer}
                  verified={Boolean(question.verified_id)}
                  onVerify={onVerify}
                />
                {(onOpenDesk || onDiscuss || onVerify) && (
                  <div className="answer-actions" role="group" aria-label={t('answer.actions')}>
                    {onOpenDesk && (
                      <button type="button" className="answer-open-desk" onClick={onOpenDesk}>
                        <PanelRightOpen size={14} aria-hidden="true" />
                        {t('desk.open')}
                      </button>
                    )}
                    {onDiscuss && <DiscussButton onDiscuss={onDiscuss} />}
                    {onVerify && snapshot && (
                      <SaveReference projectId={snapshot.project_id} question={question} />
                    )}
                  </div>
                )}
              </footer>
            </ReviewDetails>
          </>
        ) : question.status === 'cancelled' ? (
          // Stopped by its asker: said so, and it may be asked again.
          <div className="answer-stopped">
            <p className="answer-stopped-line">
              <CircleStop size={15} aria-hidden="true" />
              <strong>{t('answer.stopped')}</strong>
              <span>{t('answer.stoppedNote')}</span>
            </p>
            {onAsk && (
              <button
                type="button"
                className="answer-ask-again"
                onClick={() => onAsk(question.question)}
              >
                <RotateCcw size={13} aria-hidden="true" />
                {t('answer.askAgain')}
              </button>
            )}
          </div>
        ) : question.status === 'chat' && (!agent || (suggestions.length > 0 && onAsk)) ? (
          // Not a question about the data: a reply, and what it could ask instead.
          <div className="answer-chat">
            {agent ? null : markdown ? (
              <div className="answer-chat-text">
                <ModelMarkdown
                  text={words}
                  animate={arrived && !(lastDraft && words.startsWith(lastDraft))}
                />
              </div>
            ) : (
              <p>
                <RevealWords text={words} live={arrived} />
              </p>
            )}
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
        ) : question.status === 'chat' ? null : (
          <>
            <p
              className={unavailableData || unconfirmed ? 'answer-availability' : 'answer-problem'}
            >
              {unavailableData || unconfirmed ? (
                <Info size={16} aria-hidden="true" />
              ) : (
                <AlertTriangle size={15} aria-hidden="true" />
              )}
              <span>
                <RevealWords text={problem} live={arrived} />
              </span>
            </p>
            {question.status === 'not_answerable' && answer && (
              <AnswerPopulation answer={answer} snapshot={snapshot} confirmEmpty={false} />
            )}
            {question.status === 'not_answerable' &&
              answer?.refusal?.code === 'plan.unplanned' &&
              String(answer.refusal.params?.field ?? '').startsWith('time') &&
              onAsk && (
                <RefineTimeQuestion key={question.id} question={question.question} onAsk={onAsk} />
              )}
            {unconfirmed && answer && (
              <ReviewDetails active>
                <AnsweredBy answer={answer} />
                {(answer.fallthrough ?? []).length > 1 && (
                  <Fallthroughs
                    passed={answer.fallthrough!}
                    answer={answer}
                    error={question.error}
                  />
                )}
              </ReviewDetails>
            )}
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
            {!unconfirmed && (answer?.fallthrough ?? []).length > 1 && (
              <Fallthroughs passed={answer!.fallthrough!} answer={answer!} error={question.error} />
            )}
          </>
        )}
        {passages.length > 0 && (
          <DocumentAnswerCard
            question={question}
            passages={passages}
            projectId={snapshot?.project_id}
            canSave={Boolean(onVerify)}
            selection={documentSelection}
          />
        )}
        {onDiscuss &&
          !question.withheld &&
          question.status !== 'answered' &&
          question.status !== 'chat' &&
          question.status !== 'cancelled' &&
          !asking &&
          question.status !== 'running' && <DiscussButton onDiscuss={onDiscuss} />}
      </div>
    </article>
  );
}

type PresentedAnswerProps = Parameters<typeof AnswerCardContent>[0] & {
  onContentReady?: (ready: boolean) => void;
  hostNote?: Note;
  hostRefusal?: HostRefusal;
};

function ContentReady({ ready, onReady }: { ready: boolean; onReady?: (ready: boolean) => void }) {
  useLayoutEffect(() => {
    onReady?.(ready);
  }, [ready, onReady]);
  return null;
}

export function AnswerCard({
  onContentReady,
  hostNote,
  hostRefusal,
  ...props
}: PresentedAnswerProps) {
  const projectId = useContext(AnswerWordingProject);
  const { t: tn } = useTranslation('notes');
  const { t: tr } = useTranslation('refusals');
  const message = props.question.answer?.message ?? '';
  const terminal =
    props.question.status === 'chat' &&
    !props.question.withheld &&
    !props.question.cancel_requested &&
    (!props.agent ||
      (props.agent.turn.status === 'completed' &&
        !props.agent.turn.withheld &&
        !props.agent.turn.cancel_requested &&
        !props.agent.turn.published_sections?.length));
  const hostReply = terminal
    ? hostNote && hostNote.text === message
      ? sayNote(tn, hostNote)
      : ((hostRefusal?.text === message ? sayRefusal(tr, hostRefusal) : undefined) ??
        serverMessage(message))
    : undefined;
  // Canonical host notices need no model wording pass, even in an older conversation.
  return projectId &&
    hostReply === undefined &&
    !props.hideAnswer &&
    props.agent?.mode !== 'preface' ? (
    <TranslatedAnswerCard {...props} projectId={projectId} onContentReady={onContentReady} />
  ) : (
    <>
      <AnswerCardContent {...props} hostReply={hostReply} />
      <ContentReady ready onReady={onContentReady} />
    </>
  );
}

function TranslatedAnswerCard({
  projectId,
  onContentReady,
  ...props
}: PresentedAnswerProps & { projectId: string }) {
  const { t } = useTranslation('project');
  const wording = useAnswerWording(projectId, props.question);
  // A wording pass can also repair an answer written in the wrong language even
  // when the request's language matches the screen. Do not cover that translation
  // with the original sections; normal completion keeps the published nodes intact.
  const agent =
    props.agent && wording.question.answer?.message !== props.question.answer?.message
      ? { ...props.agent, turn: { ...props.agent.turn, published_sections: [] } }
      : props.agent;
  return (
    <>
      {wording.pending && (
        <p className="answer-wording-status" role="status">
          <Loader2 size={14} className="spin" />
          {t('answer.translating')}
        </p>
      )}
      {wording.failed && (
        <p className="answer-wording-status" role="alert">
          {t('answer.translationFailed')}{' '}
          <button type="button" onClick={wording.retry}>
            {t('answer.translationRetry')}
          </button>
        </p>
      )}
      <AnswerCardContent {...props} question={wording.question} agent={agent} />
      <ContentReady ready={!wording.pending} onReady={onContentReady} />
    </>
  );
}
