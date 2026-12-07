import { CalculationAvailability, recountNote } from './CalculationAvailability';
import { Fallthroughs } from './AnswerFallthroughs';
import { hasAnswerDetails } from './answer-details';
import { relatedRecordsPopulation } from '../../lib/answer-population';
import { AnswerPopulation } from './AnswerPopulation';
import { AnswerWordingProject, useAnswerWording } from './AnswerWording';
import {
  AlertTriangle,
  BookPlus,
  ChevronDown,
  CircleStop,
  ListTree,
  Info,
  Loader2,
  LockKeyhole,
  MessageSquareReply,
  RotateCcw,
  Route,
  Sparkles,
  FileText,
} from 'lucide-react';
import {
  useContext,
  useId,
  useLayoutEffect,
  useMemo,
  useState,
  type CSSProperties,
  type ReactNode,
} from 'react';
import { Trans, useTranslation } from 'react-i18next';
import { pickText, textForms } from '../../lib/display-text';
import { ModelMarkdown } from '../../components/ModelMarkdown';
import { AgentResponse } from './AgentResponse';
import { locale } from '../../i18n';
import { answerKnowledgeLanguage, answerLanguage } from '../../lib/answer-language';
import type { AgentTurn } from '../../lib/agentChat';
import type { LiveTurn } from '../../lib/agentProgress';
import { answerTrend } from '../../lib/answer-trend';
import { answerColumns, cellText, figure, type ColumnFormat } from '../../lib/answer-columns';
import {
  KNOWLEDGE_LANGUAGES,
  type KnowledgeLanguage,
  type KnowledgeSnapshot,
} from '../../lib/knowledge';
import { AnswerNotes } from './AnswerNotes';
import { AnswerReason } from './AnswerReason';
import { proseRepeats } from './reason-in-prose';
import type { Answer, ClarifyReply, DocumentEvidence, Question } from '../../lib/questions';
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
import { DocumentAnswerCard } from './DocumentAnswerCard';
import {
  documentAnswerPassages,
  documentReferences,
  type DocumentReferenceSelection,
} from './document-references';
import { sayNote, sayNoteText, type Note } from '../../lib/notes';
import { serverMessage } from '../../lib/server-messages';
import { sayRefusal, type HostRefusal } from '../../lib/refusals';
import { RefineTimeQuestion } from './RefineTimeQuestion';
import { currentAnswerDoubt, outcomeOfAnswer } from '../../lib/answer-quality';
import { questionLabels } from './question-labels';
import { AnswerFeedback } from './AnswerFeedback';
import { AnswerFix } from './AnswerFix';
import { AnswerAssumptions } from './AnswerAssumptions';

/** Rows few enough that the table is the answer even under a chart. */
// What a period with no rows is said as (the answer's note codes).
const NO_DATA_NOTES = ['period.no_data', 'period.no_data_before'];

/** The same question asked again (a stopped or failed one). */
function AskAgain({ onAsk }: { onAsk: () => void }) {
  const { t } = useTranslation('project');
  return (
    <button type="button" className="answer-ask-again" onClick={onAsk}>
      <RotateCcw size={13} aria-hidden="true" />
      {t('answer.askAgain')}
    </button>
  );
}

const SMALL_TABLE_ROWS = 12;

/** A few measures share a row, but that alone establishes neither a scale nor a part–whole relation. */
function Figures({ answer, formats }: { answer: Answer; formats: ColumnFormat[] }) {
  const values = answer.rows[0].map((value, i) => figure(value, formats[i]));
  const short = answer.rows[0].map((value, i) => cellText(value, formats[i]));
  const full = answer.rows[0].map((value, i) => cellText(value, formats[i], true));
  return (
    <div className="answer-figures-box">
      <div className="answer-figures" data-count={values.length}>
        {answer.columns.map((column, i) => (
          <div key={column} className="answer-figure" style={{ ['--i' as string]: i }}>
            <span className="answer-figure-label">{column}</span>
            <strong>{short[i]}</strong>
            {values[i] !== null && full[i] !== short[i] && <small>{full[i]}</small>}
          </div>
        ))}
      </div>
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
export function CalculationResult({
  answer,
  snapshot,
  onSelectRow,
}: {
  answer: Answer;
  snapshot?: KnowledgeSnapshot;
  onSelectRow?: (row: number) => void;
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
    answer.notes.some((note) => NO_DATA_NOTES.includes(note.code)) &&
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

  // One row of a few measures and nothing else (two user counts, say): figures side by side,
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
          onSelectRow={onSelectRow}
        />
      )}
    </>
  );
}

function DetailsButton({ question, onOpen }: { question: Question; onOpen?: () => void }) {
  const { t } = useTranslation('project');
  // The answer explorer is the one place an answer's details open.
  if (!onOpen || !hasAnswerDetails(question)) return null;
  return (
    <div className="answer-evidence">
      <button type="button" onClick={() => onOpen()}>
        <ListTree size={14} aria-hidden="true" />
        <strong className="answer-evidence-label">{t('details.open')}</strong>
      </button>
    </div>
  );
}

/** Which path answered, when it was not the QuerySpec: SQL the model wrote is said as such. */
function AnsweredBy({ answer }: { answer: Answer }) {
  const { t } = useTranslation('project');
  const engine = answer.engine ?? 'queryspec';
  // The answer shown was itself doubted by its reading: it stands for want of another.
  const doubt = currentAnswerDoubt(answer);
  const doubted = doubt && (
    <p className="answer-engine" data-tone="warning">
      <AlertTriangle size={14} aria-hidden="true" />
      <span>{t('paths.doubtedKept', { problem: doubt.reason })}</span>
    </p>
  );
  if (engine === 'queryspec') return doubted || null;
  const direct = engine === 'direct';
  return (
    <>
      <p className="answer-engine" data-engine={engine}>
        {direct ? <Info size={14} aria-hidden="true" /> : <Route size={14} aria-hidden="true" />}
        <span>{direct ? t('paths.byDirect') : t('paths.byOntop')}</span>
      </p>
      {doubted}
    </>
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

/** Text reduced to its letters and digits, for telling two sayings of one thing apart. */
const bare = (text: string) => text.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, '');

/** The script most of a text's letters are in: what its reader must read. */
export function scriptOf(text: string): 'hangul' | 'kana' | 'latin' | 'other' {
  const count = (re: RegExp) => (text.match(re) ?? []).length;
  const found = [
    ['hangul', count(/[\uac00-\ud7a3]/g)],
    ['kana', count(/[\u3040-\u30ff]/g)],
    ['latin', count(/[A-Za-z]/g)],
  ] as const;
  const [script, n] = [...found].sort((a, b) => b[1] - a[1])[0];
  return n ? script : 'other';
}

/** Whether two sayings are one, but for a word ending ("기준으로 나눈다", "로 나눈다"):
 *  nine in ten of their letter pairs shared. */
function oneSaying(a: string, b: string): boolean {
  const [x, y] = [bare(a), bare(b)];
  if (x === y) return true;
  const pairs = (text: string) => {
    const seen = new Map<string, number>();
    for (let i = 0; i < text.length - 1; i++)
      seen.set(text.slice(i, i + 2), (seen.get(text.slice(i, i + 2)) ?? 0) + 1);
    return seen;
  };
  const [px, py] = [pairs(x), pairs(y)];
  let shared = 0;
  for (const [pair, n] of px) shared += Math.min(n, py.get(pair) ?? 0);
  return (2 * shared) / Math.max(1, x.length + y.length - 2) >= 0.9;
}

type Saying = { text: string; language?: KnowledgeLanguage };
type Passage = {
  key: string;
  document: string;
  segment: number;
  quote: string;
  /** Each word or instance the passage is about, with what it is (definition, metric...). */
  terms: { about: string; kinds: DocumentEvidence['kind'][] }[];
  /** The analysis' sayings of it, but one that is the quote's own words. */
  sayings: Saying[];
};

/** The analysis' text of an evidence in the reader's language, and that language. */
function saying(item: DocumentEvidence): Saying {
  // Evidence.text is an analysis explanation, not the verbatim source quote. Its words
  // prepared with the analysis in the reader's language come first (kept, not asked:
  // display-text.pickText); else its own, whose language only an unambiguous script tells
  // (Latin text and Han characters alone do not).
  const kept = pickText({ description: item.text, forms: textForms(item.texts) });
  const language =
    kept.state === 'ready' && KNOWLEDGE_LANGUAGES.includes(kept.language as KnowledgeLanguage)
      ? (kept.language as KnowledgeLanguage)
      : /[\uac00-\ud7a3]/.test(item.text)
        ? 'ko'
        : /[\u3040-\u30ff]/.test(item.text)
          ? 'ja'
          : undefined;
  return { text: kept.description, language };
}

/** One passage of a document once, however many of the answer's words it speaks to. */
function passages(evidence: DocumentEvidence[]): Passage[] {
  const found = new Map<string, Passage>();
  for (const item of evidence) {
    const key = `${item.document_id}:${item.segment}:${bare(item.quote)}`;
    const passage = found.get(key) ?? {
      key,
      document: item.document,
      segment: item.segment,
      quote: item.quote.trim(),
      terms: [],
      sayings: [],
    };
    found.set(key, passage);
    const about = item.about.trim();
    const term = passage.terms.find((t) => t.about === about);
    if (term) {
      if (!term.kinds.includes(item.kind)) term.kinds.push(item.kind);
    } else passage.terms.push({ about, kinds: [item.kind] });
    const said = item.text ? saying(item) : undefined;
    if (
      said?.text &&
      bare(said.text) !== bare(passage.quote) &&
      !passage.sayings.some((s) => oneSaying(s.text, said.text))
    )
      passage.sayings.push(said);
  }
  return [...found.values()];
}

/**
 * What the project's documents say about the answer's words and instances: each passage
 * once, as a card. The words it speaks to (and what they are, as tags) head it, its own
 * words are quoted, the document and the piece it is from stand under; the analysis'
 * explanation is folded beneath (shown where the quote is in another script), and left
 * out where it is the quote's own words.
 */
function DocumentsSay({ evidence }: { evidence: DocumentEvidence[] }) {
  const { t } = useTranslation('project');
  if (!evidence.length) return null;
  const read = passages(evidence);
  const explanationLabel = (s: Saying) =>
    s.language
      ? t('answer.analysisExplanationIn', {
          language: t(`languages.${s.language}`, { ns: 'knowledge' }),
        })
      : t('answer.analysisExplanation');
  return (
    <section className="answer-documents" aria-label={t('answer.documentsSay')}>
      <h4>
        <FileText size={13} aria-hidden="true" />
        {t('answer.documentsSay')}
        <span className="answer-documents-count">{read.length}</span>
      </h4>
      <ul>
        {read.map((passage) => (
          <li key={passage.key} className="answer-document">
            <div className="answer-document-terms">
              {passage.terms.map((term) => (
                <span key={term.about} className="answer-document-term">
                  {term.about && <strong>{term.about}</strong>}
                  {term.kinds.map((kind) => (
                    <span key={kind} className="answer-documents-kind" data-kind={kind}>
                      {t(`answer.statementKind.${kind}`)}
                    </span>
                  ))}
                </span>
              ))}
            </div>
            {passage.quote ? (
              <blockquote className="answer-document-quote" aria-label={t('answer.documentQuote')}>
                <ModelMarkdown text={passage.quote} />
              </blockquote>
            ) : (
              // No quote: the analysis' words are the passage's, said to be the analysis'.
              passage.sayings.map((s) => (
                <div key={s.text} className="answer-document-saying">
                  <small>{explanationLabel(s)}</small>
                  <p lang={s.language}>{s.text}</p>
                </div>
              ))
            )}
            {passage.quote &&
              passage.sayings.map((s) =>
                // In another script than the quote (an English document read in Korean),
                // the analysis' words are the only ones the reader reads: shown, not folded.
                scriptOf(s.text) !== scriptOf(passage.quote) ? (
                  <div key={s.text} className="answer-document-saying">
                    <small>{explanationLabel(s)}</small>
                    <p lang={s.language}>{s.text}</p>
                  </div>
                ) : (
                  <details key={s.text} className="answer-document-explanation">
                    <summary>{explanationLabel(s)}</summary>
                    <p lang={s.language}>{s.text}</p>
                  </details>
                ),
              )}
            <span className="answer-document-source">
              <FileText size={12} aria-hidden="true" />
              {t('answer.documentAt', { document: passage.document, segment: passage.segment + 1 })}
            </span>
          </li>
        ))}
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
  question: recordedQuestion,
  canReply = false,
  replying = false,
  replyFailed = false,
  onReply,
  onRemember,
  onVerify,
  onOpenKnowledge,
  onDiscuss,
  onOpenDesk,
  suggestions = [],
  onAsk,
  snapshot: recordedSnapshot,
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
  proseBelow,
  beforeResponse,
}: {
  question: Question;
  canReply?: boolean;
  /** The last reply to this question failed. */
  replyFailed?: boolean;
  replying?: boolean;
  onReply?: (reply: ClarifyReply) => void;
  onRemember?: (assumption: number) => void;
  /** An editor confirms an answer a later path gave: it becomes an example. */
  onVerify?: () => void;
  onOpenKnowledge?: () => void;
  /** Opens the knowledge steward on this answer, with words to start from. */
  onDiscuss?: (seed?: string) => void;
  /** Opens the answer on the desk: its data, what to ask next, what it was counted from. */
  onOpenDesk?: (row?: number) => void;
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
  /** The agent's final prose shown under this result; a reason it already says is not repeated. */
  proseBelow?: string;
  beforeResponse?: ReactNode;
}) {
  const { t } = useTranslation('project');
  const { t: tn } = useTranslation('notes');
  const { t: tr } = useTranslation('refusals');
  const language = locale();
  const snapshot = useMemo(
    () => answerKnowledgeLanguage(recordedSnapshot, language),
    [recordedSnapshot, language],
  );
  const question = useMemo(
    () =>
      recordedQuestion.answer && !recordedQuestion.withheld
        ? {
            ...recordedQuestion,
            answer: answerLanguage(recordedQuestion.answer, recordedSnapshot, language),
          }
        : recordedQuestion,
    [recordedQuestion, recordedSnapshot, language],
  );
  const documentDialogId = useId();
  const termsId = useId();
  const [termsOpen, setTermsOpen] = useState(false);
  const [selectedDocumentId, setSelectedDocumentId] = useState<string | null>(null);
  const [lastDraft, setLastDraft] = useState(draft);
  if (draft && draft !== lastDraft) setLastDraft(draft);
  const shownDraft = draft || (finishing ? lastDraft : '');
  const assumed = question.answer?.spec?.assumed_terms ?? [];
  // An editor fixes the knowledge from an answer the knowledge computed (AnswerFix).
  const fixable = Boolean(
    onVerify && snapshot && question.status === 'answered' && question.answer?.sql,
  );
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
  const passages = agent?.mode === 'preface' ? [] : documentAnswerPassages(question, agent?.turn);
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
  // Days the data holds none of are a notice, not a problem: refused coded as such since
  // 2026-12-08 (core/query/answer.py), the note alone before.
  const unavailableData =
    question.status === 'not_answerable' &&
    (!answer?.refusal || NO_DATA_NOTES.includes(answer.refusal.code)) &&
    answer?.notes.find((note) => NO_DATA_NOTES.includes(note.code));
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
    return beforeResponse || (!repeated && !embedded) ? (
      <article className="qa" aria-label={question.question}>
        {!repeated && !embedded && <p className="qa-question">{question.question}</p>}
        {!question.withheld && beforeResponse}
      </article>
    ) : null;
  // What the agent said comes first and its work under it, in the order they happened:
  // while its words are shown here, the work it does next is drawn beneath them.
  const proseFirst = Boolean(
    agent && !question.withheld && (question.status === 'running' || question.status === 'chat'),
  );
  return (
    <article className="qa" aria-label={question.question}>
      {!repeated && !embedded && <p className="qa-question">{question.question}</p>}
      {!question.withheld && !proseFirst && beforeResponse}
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
        data-compact={
          (question.status === 'answered' &&
            answer &&
            answer.rows.length > 0 &&
            answer.rows.length <= 3 &&
            answer.columns.length <= 3) ||
          undefined
        }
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
        {agent && proseFirst && (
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
        {proseFirst && beforeResponse}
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
            <AnswerAssumptions answer={answer} />
            <AnswerPopulation answer={answer} snapshot={snapshot} />
            <div
              className={onOpenDesk ? 'answer-result-open' : undefined}
              onClick={
                onOpenDesk
                  ? (event) => {
                      if (
                        (event.target as HTMLElement).closest('button, a, input, tbody tr') ||
                        window.getSelection()?.toString()
                      )
                        return;
                      onOpenDesk();
                    }
                  : undefined
              }
            >
              <CalculationResult answer={answer} snapshot={snapshot} onSelectRow={onOpenDesk} />
            </div>
            <ReviewDetails active={unconfirmed}>
              <AnswerReason
                text={
                  (!unconfirmed && onOpenDesk && proseBelow?.trim()) ||
                  proseRepeats(proseBelow, answer.reason_shown ?? '')
                    ? ''
                    : (answer.reason_shown ?? '')
                }
              />
              {/* What to heed and how it was read come after the answer, not before it. */}
              <AnsweredBy answer={answer} />
              <DocumentsSay evidence={answer.evidence ?? []} />
              {/* One row: the way into the answer first, then what to read beside it. */}
              <footer className="answer-footer">
                <div className="answer-context" role="group" aria-label={t('answer.information')}>
                  <DetailsButton question={question} onOpen={onOpenDesk} />
                  <AnswerNotes notes={answer.notes ?? []} compact />
                  {assumed.length > 0 && (
                    <button
                      type="button"
                      className="answer-term-toggle"
                      aria-expanded={termsOpen}
                      aria-controls={termsId}
                      aria-label={t('answer.termReview', { count: assumed.length })}
                      title={t('answer.termReview', { count: assumed.length })}
                      onClick={() => setTermsOpen((open) => !open)}
                    >
                      <BookPlus size={13} aria-hidden="true" />
                      <span aria-hidden="true">
                        {t('answer.termReviewShort', { count: assumed.length })}
                      </span>
                      <ChevronDown size={12} aria-hidden="true" />
                    </button>
                  )}
                  {/* The explorer says the version beside the answer it opens; here it is
                      said only to a screen reader, unless there is no explorer to open. */}
                  <span
                    className={
                      onOpenDesk && hasAnswerDetails(question)
                        ? 'visually-hidden'
                        : 'answer-context-version'
                    }
                  >
                    {t('evidence.version', { version: answer.knowledge_version })}
                  </span>
                </div>
                {(onDiscuss || fixable || question.project_id) && (
                  <div className="answer-actions" role="group" aria-label={t('answer.actions')}>
                    <AnswerFeedback question={question} />
                    {fixable && <AnswerFix question={question} snapshot={snapshot!} />}
                    {onDiscuss && <DiscussButton onDiscuss={onDiscuss} />}
                  </div>
                )}
              </footer>
              {assumed.length > 0 && (
                <div id={termsId} className="answer-term-review" hidden={!termsOpen}>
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
                </div>
              )}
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
            {onAsk && <AskAgain onAsk={() => onAsk(question.question)} />}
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
              <AskAgain onAsk={() => onAsk(question.question)} />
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
            onExplore={onOpenDesk ? () => onOpenDesk() : undefined}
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
