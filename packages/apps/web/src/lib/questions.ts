import i18n from '../i18n';
import type { Change } from './knowledge';
import { locale } from '../i18n';
import type { Note } from './notes';
import { request } from './api';
import { observeCalculationPreview } from './calculation-preview-clock';

export type Dimension = { table: string; column: string; label: string; time_grain: string | null };
/**
 * A figure made of the other measures (by their order): a difference, a share, a ratio …, or
 * each row's place among the rows by one of them (rank … ntile), the lowest first or not.
 */
export type Derived = {
  op:
    | 'difference'
    | 'sum'
    | 'ratio'
    | 'change_rate'
    | 'share'
    | 'running_total'
    | 'moving_average'
    | 'previous'
    | 'rank'
    | 'dense_rank'
    | 'percent_rank'
    | 'cume_dist'
    | 'ntile'
    | 'formula';
  of: number;
  other?: number | null;
  within?: number | null;
  lowest?: boolean | null;
  buckets?: number | null;
  /** What `formula` computes, of which `of` is the first measure read. */
  formula?: FigureFormula | null;
};
/** A measure by its place, a number, or two of these combined. */
export type FigureFormula = {
  measure?: number | null;
  number?: number | null;
  op?: '+' | '-' | '*' | '/' | null;
  left?: FigureFormula | null;
  right?: FigureFormula | null;
};
/** The places of the measures a derived one is made of, each once, in the order it reads them. */
export function measuresOf(derived: Derived): number[] {
  const read = (node?: FigureFormula | null): number[] =>
    !node ? [] : node.measure != null ? [node.measure] : [...read(node.left), ...read(node.right)];
  const places = derived.formula
    ? read(derived.formula)
    : [derived.of, ...(derived.other != null ? [derived.other] : [])];
  return [...new Set(places)];
}
export type Measure = {
  metric: string | null;
  label: string;
  /** Requested places in the displayed unit, including percentages. */
  decimals?: number | null;
  divide_by: string | null;
  /** How an ad-hoc measure (one without a metric) adds up, over which table and column. */
  aggregation?: string | null;
  table?: string | null;
  column?: string | null;
  /** Conditions on this measure alone (a ratio's numerator), and the rows it needs elsewhere. */
  filters?: ConditionNode[];
  rows_in?: object[];
  derive?: Derived | null;
};

export type Condition = { table: string; column: string; op: string; value: string | string[] };
/**
 * A node of a condition tree: the rows where every one of its conditions holds (all_of),
 * at least one (any_of) or none (none_of), or a number computed on each row compared.
 */
export type ConditionTree = {
  all_of: ConditionNode[];
  any_of: ConditionNode[];
  none_of: ConditionNode[];
};
/** A filter: one column's condition, or a tree of conditions. */
export type ConditionNode = Condition | ConditionTree;
/** Whether a filter is one column's condition (not a tree of them). */
export const isCondition = (c: ConditionNode): c is Condition => 'column' in c;
export type TermRef = { table?: string | null; column?: string | null; values?: string[] };

export type ClarifyOption = {
  label: string;
  description: string;
  meaning: string;
  refers: TermRef[];
  /** Server-provided relationship choice for one reference in the saved query. */
  join_path?: {
    start: string;
    table: string;
    field: string;
    via: string[];
    signature: string;
  } | null;
};

/**
 * `term`: a word the knowledge does not know, worth keeping once answered;
 * `choice`: a value the question left open, answered for that question alone.
 */
export type Clarification = {
  kind?: 'term' | 'choice';
  /** mapping: a number for each value, asked with concrete proposals (used for this conversation only). */
  reads_as?: 'stored' | 'computed' | 'condition' | 'mapping';
  term: string;
  question: string;
  options: ClarifyOption[];
};

/** How a clarification is answered; `remember` keeps it as a term, for review. */
export type ClarifyReply = {
  option?: number;
  text?: string;
  remember?: boolean;
  scope_selection_id?: string;
  selected_parts?: number[];
};

/** Saved subquestions; selections refer to these indexes, never parsed display text. */
export type ScopeSelection = {
  id: string;
  parts: { index: number; question: string }[];
  max_selected: number;
};

/** The exact offered choices reviewed together; the server revalidates each snapshot. */
export type ClarificationBatchItem = {
  question_id: string;
  knowledge_version: number;
  clarification: Clarification | null;
  scope_selection: ScopeSelection | null;
  reply: ClarifyReply;
};

export type Answer = {
  question: string;
  /**
   * chat: not a question about the data (a greeting), replied to in words. cancelled:
   * stopped by its asker; what its queries scanned so far is still billed (billed_bytes).
   */
  status: 'answered' | 'needs_clarification' | 'not_answerable' | 'failed' | 'chat' | 'cancelled';
  /** The model its calls were made to; absent on an answer kept before it was said. */
  model_id?: string;
  /** What every query it ran was billed, answered or not (a stopped one's too). */
  billed_bytes?: number;
  spec: {
    measures: Measure[];
    dimensions: Dimension[];
    /** The declared population of a record list; absent in older answers. */
    records_from?: { table: string } | null;
    filters?: ConditionNode[];
    period: { start: string; end: string } | null;
    /** The first or last n, when the question asked for them, by one of the measures (the
     * first unless it says which); `offset`: after how many others. */
    top?: { n: number; lowest: boolean; measure?: number } | null;
    offset?: number;
    reason: string;
    used_terms?: string[];
    assumed_terms?: { term: string; meaning: string; refers: TermRef[] }[];
  } | null;
  /** The path that answered: the QuerySpec, Ontop, or SQL the model wrote. */
  engine?: Engine;
  /** The spec engine that wrote the QuerySpec (KNORIA_SPEC_ENGINE), e.g. "llm". */
  spec_engine?: string;
  /** What a path wrote before its SQL when that is not the SQL (Ontop's SPARQL). */
  source?: string;
  /** The paths that did not answer before the one that did, and why. */
  fallthrough?: Fallthrough[];
  /** What the project's documents say about what the answer is about (from the graph). */
  evidence?: DocumentEvidence[];
  sql: string;
  sql_pretty?: string;
  columns: string[];
  /** Each column's type as the engine said it, beside `columns`; '' where not known. */
  column_types?: string[];
  /** Producer roles for these exact output columns; absent on older answers. */
  column_schema?: import('./api/schema.gen').components['schemas']['ColumnSchema'] | null;
  /**
   * How each column reads, the server's (core/query/readings.py): 'percent' a share of a
   * whole, 'percentage_points' a gap of fractions, 'usd' a dollar amount, 'number' or ''.
   */
  column_readings?: string[];
  /** What a person reads over a column its query named for itself alone, by that name. */
  headings?: Record<string, string>;
  rows: (string | null)[][];
  /** How many rows there are, where only the first of them are in `rows` and they were counted. */
  total_rows?: number | null;
  notes: Note[];
  /** How the spec read the question, in the reader's words (the server's shown_reason). */
  reason_shown?: string;
  message: string;
  /** Why it was not answered, coded (core/query/refusals.py); none when it was. */
  refusal?: { code: string; params?: Record<string, unknown> } | null;
  clarification: Clarification | null;
  scope_selection?: ScopeSelection | null;
  knowledge_version: number;
  elapsed_ms: Record<string, number>;
  scanned_bytes: number;
  /** What the engine read for it, recorded with it; none for an answer from before that. */
  read?: import('./answer-basis').AnswerRead | null;
};

/** Every row of an answer the screen cut, as a file: how far it is, or why there is none. */
export type FullResult = import('./api/schema.gen').components['schemas']['FullResultState'];

export type Engine = 'queryspec' | 'ontop' | 'direct';

export type DocumentEvidence = {
  document_id: string;
  document: string;
  kind: 'definition' | 'rule' | 'metric' | 'fact';
  text: string;
  quote: string;
  segment: number;
  /** The word or the instance it is about, as the answer named it. */
  about: string;
  /** Its text in the project's other languages, prepared with the document's analysis. */
  texts?: Record<string, string>;
};

export type Fallthrough = {
  engine: Engine;
  code?: string;
  kind:
    | 'shape'
    | 'not_answerable'
    | 'compile'
    | 'run'
    | 'empty'
    | 'doubted'
    | 'intent'
    | 'sent_back'
    | 'plan_refused'
    | 'failed';
  reason: string;
  /** Of one held from every later path (plan_refused): the construct that held it (join.via). */
  held_by?: string;
  shape?: string;
  sql?: string;
  /** What is shown of it beside a later path's answer whose SQL its words contradict. */
  shown?: Note | null;
};

export type Question = {
  /** Present on server projections; optimistic local entries may not have it yet. */
  project_id?: string;
  id: string;
  /** Current repository revision, including explicit preview removal. */
  revision?: number;
  conversation_id: string;
  question: string;
  asked_at: string;
  finished_at: string | null;
  status:
    | 'running'
    | 'answered'
    | 'needs_clarification'
    | 'clarified'
    | 'not_answerable'
    | 'failed'
    | 'chat'
    | 'split'
    | 'cancelled';
  parts?: string[];
  parent_id?: string;
  /** A calculation inside this user turn; never another user message. */
  agent_turn_id?: string;
  reference_day?: string | null;
  /** The model it is answered with, picked by its asker; '' or absent: the default. */
  model_id?: string;
  response_language?: 'ko' | 'en' | 'ja' | null;
  /** Its asker stopped it while it ran: the answer loop stops at its next path or query. */
  cancel_requested?: boolean;
  /** While it runs: the path currently being read and its most recent operation. */
  stage?: Engine | '';
  step?: Step | '';
  /** While it runs: the paths tried before the one now trying, that did not answer. */
  tried?: Engine[];
  answer: Answer | null;
  /** Checked calculation while the worker still gathers supplementary evidence. */
  calculation_preview?: {
    id: string;
    revision: number;
    created_at: string;
    expires_at: string;
    observed_at?: string;
    answer: Answer;
  } | null;
  error: string;
  term_answer: {
    question_id: string;
    option: number | null;
    text: string | null;
    remember?: boolean;
    scope_selection_id?: string;
    selected_parts?: number[];
  } | null;
  /** The answer to a clarification this question was answered with, kept nowhere else. */
  /** `assumption`: a proposal agreed to, this conversation's assumption, never kept in the knowledge. */
  applied_answer?: {
    term: string;
    meaning: string;
    assumption?: { offered?: string[]; agreed: string } | null;
  } | null;
  /**
   * A word the question taught. `change_id`: it waits for review as a pending change;
   * `version`: taught before words waited, the version it went into.
   */
  knowledge_added: {
    term: string;
    meaning: string;
    change_id?: string | null;
    version?: number | null;
  } | null;
  remembered?: number[];
  ontop?: OntopRun | null;
  /** Confirmed right by an editor: the example it became for questions alike. */
  verified_id?: string;
  /** A reader said the answer did not help (gap_queue): a signal, nothing more. */
  feedback?: 'down' | null;
  feedback_reason?: string;
  /**
   * Served without its answer, and why (application/questions/answer_scope.py): its
   * reader's data access no longer covers what it read. '' or absent: served whole.
   */
  withheld?: string;
  /** Opaque evidence that the served row had fields removed for the reader's scope. */
  projection_scope?: string;
};

/** The reasons an answer is withheld that this screen says in its own words. */
const WITHHELD = new Map<string, 'narrowed' | 'condition'>([
  ['access.narrowed', 'narrowed'],
  ['access.condition', 'condition'],
]);

/** Why a question is served without its answer, as the screen words it. */
export function withheldReason(code: string): 'narrowed' | 'condition' | 'other' {
  return WITHHELD.get(code) ?? 'other';
}

export type QueryStep =
  'prepare' | 'search' | 'interpret' | 'retry' | 'data_clock' | 'query' | 'review' | 'evidence';

/** A path's observed work. Direct SQL may include completed reads and the current batch. */
type DirectStep = 'direct_write' | 'direct_run' | 'direct_check';
export type Step =
  | QueryStep
  | 'ontop_write'
  | 'ontop_translate'
  | 'ontop_run'
  | DirectStep
  | `${DirectStep}:${number}`
  | `direct_explore:${number}:${number}`;

export type OntopRun = {
  status: 'running' | 'answered' | 'not_answerable' | 'failed';
  sparql: string;
  sql: string;
  columns: string[];
  /** Each column's type as the engine said it, beside `columns`; '' where not known. */
  column_types?: string[];
  column_schema?: import('./api/schema.gen').components['schemas']['ColumnSchema'] | null;
  rows: (string | null)[][];
  message: string;
  /** Null when the two were not compared: either result was cut at the rows shown. */
  same_as_answer: boolean | null;
  /** More rows than an answer shows: these are the first of them. */
  truncated?: boolean;
  elapsed_ms: number;
};

export type Conversation = { id: string; title: string; created_at: string; updated_at: string };

/** What a deleted conversation leaves to the project, by id: project knowledge, not history. */
export type ConversationKept = {
  /** Questions an example or a reference case names, taken out of the conversation. */
  questions: string[];
  verified: string[];
  references: string[];
  knowledge_changes: string[];
};

export type ConversationDeleted = {
  id: string;
  questions_deleted: number;
  turns_deleted: number;
  kept: ConversationKept;
};

/**
 * A question as the screen shows it the moment it is sent, before the API has it: running,
 * in the conversation it was asked in ('' for a new one). The API's record replaces it.
 */
export function sending(question: string, conversationId: string | null): Question {
  return {
    id: `sending-${Date.now()}`,
    conversation_id: conversationId ?? '',
    question,
    asked_at: new Date().toISOString(),
    finished_at: null,
    status: 'running',
    stage: '',
    step: '',
    answer: null,
    error: '',
    term_answer: null,
    knowledge_added: null,
  };
}

/** Still being answered: the question, or the Ontop reading compared with it. */
/**
 * How often a running question is read again: twice a second for its first ten seconds,
 * when most answers and every step change come, then every two seconds (at two
 * seconds throughout, an answer stored waited a second on average to be shown).
 */
export const POLL_FAST_MS = 500;
export const POLL_MS = 2000;
export const POLL_FAST_FOR_MS = 10_000;

export function pollEvery(askedAt: string, now: number = Date.now()): number {
  const asked = new Date(askedAt).getTime();
  if (Number.isNaN(asked)) return POLL_MS;
  return now - asked < POLL_FAST_FOR_MS ? POLL_FAST_MS : POLL_MS;
}

export const isRunning = (question: Question) =>
  question.status === 'running' || question.ontop?.status === 'running';

/**
 * A question as the screen holds it: one whose stop is recorded is stopped for the person
 * at once, though its run ends at its next path or query (then kept cancelled). Read so
 * wherever it is read: the stream, a poll, the conversation.
 */
export function asShown(question: Question): Question {
  observeCalculationPreview(question);
  return question.status === 'running' && question.cancel_requested
    ? { ...question, status: 'cancelled', stage: '', step: '', tried: [] }
    : question;
}

/** A model a question may be answered with, as the composer offers it. */
export type QuestionModel = {
  id: string;
  label: string;
  /** What the composer says of it beside its name (project:composer.modelKind.*). */
  kind: 'balanced' | 'deep' | 'fast' | 'other';
};

/** What the composer offers: the models (the default first), and whether to stop. */
export type QuestionOptions = {
  models: QuestionModel[];
  default_model: string;
  stop: boolean;
  time_zone?: string;
  agent_chat?: boolean;
};

const base = (projectId: string) => `/projects/${encodeURIComponent(projectId)}`;
const chat = (projectId: string) => `${base(projectId)}/chat`;
const fullResult = (projectId: string, questionId: string) =>
  `${base(projectId)}/questions/${encodeURIComponent(questionId)}/full-result`;

export const questionsApi = {
  conversations: (projectId: string) =>
    request<{ conversations: Conversation[] }>(`${chat(projectId)}/conversations`),
  renameConversation: (projectId: string, conversationId: string, title: string) =>
    request<Conversation>(
      `${base(projectId)}/conversations/${encodeURIComponent(conversationId)}`,
      { method: 'PATCH', body: JSON.stringify({ title }) },
    ),
  /** Delete a conversation and its answers (its starter, or an owner); kept knowledge is said. */
  deleteConversation: (projectId: string, conversationId: string) =>
    request<ConversationDeleted>(
      `${base(projectId)}/conversations/${encodeURIComponent(conversationId)}`,
      { method: 'DELETE' },
    ),
  inConversation: async (projectId: string, conversationId: string) => {
    const read = await request<{ questions: Question[] }>(
      `${chat(projectId)}/conversations/${encodeURIComponent(conversationId)}/questions`,
    );
    return { questions: read.questions.map(asShown) };
  },
  question: async (projectId: string, questionId: string, signal?: AbortSignal) =>
    asShown(
      await request<Question>(`${chat(projectId)}/questions/${encodeURIComponent(questionId)}`, {
        signal,
      }),
    ),
  ask: (projectId: string, question: string, conversationId?: string, modelId?: string) =>
    request<Question>(`${chat(projectId)}/questions`, {
      method: 'POST',
      body: JSON.stringify({
        question,
        response_language: locale(),
        conversation_id: conversationId ?? null,
        model_id: modelId ?? null,
      }),
    }),
  /** Stop a question while it runs (its asker, or an owner); one ended is returned as it is. */
  cancel: async (projectId: string, questionId: string) =>
    asShown(
      await request<Question>(
        `${chat(projectId)}/questions/${encodeURIComponent(questionId)}/cancel`,
        { method: 'POST' },
      ),
    ),
  options: (projectId: string, signal?: AbortSignal) =>
    request<QuestionOptions>(`${chat(projectId)}/question-options`, { signal }),
  compare: (projectId: string, questionId: string) =>
    request<Question>(`${base(projectId)}/questions/${encodeURIComponent(questionId)}/compare`, {
      method: 'POST',
    }),
  /** Every row of its answer, for one the screen cut (knoria_api/full_results.py): asked for
   * with the titles its columns have on this screen, then read until it is made or refused. */
  askFullResult: (projectId: string, questionId: string, columns: string[]) =>
    request<FullResult>(fullResult(projectId, questionId), {
      method: 'POST',
      body: JSON.stringify({ columns }),
    }),
  fullResult: (projectId: string, questionId: string, signal?: AbortSignal) =>
    request<FullResult>(fullResult(projectId, questionId), { signal }),
  stopFullResult: (projectId: string, questionId: string) =>
    request<FullResult>(fullResult(projectId, questionId), { method: 'DELETE' }),
  remember: (projectId: string, questionId: string, assumption: number) =>
    request<Question>(`${base(projectId)}/questions/${encodeURIComponent(questionId)}/remember`, {
      method: 'POST',
      body: JSON.stringify({ assumption }),
    }),
  /** The form of a fix of `kind`, filled by Claude from the answer (answer_fix.py). */
  fix: (projectId: string, questionId: string, body: { kind: FixKind; note: string }) =>
    request<FixDraft>(`${base(projectId)}/questions/${encodeURIComponent(questionId)}/fix`, {
      method: 'POST',
      // The screen's language: what the filler says, when the note does not tell one. What it
      // read of the documents is sent back with what is saved (AnswerFix readWith).
      body: JSON.stringify({ ...body, language: screenLanguage(), returns_read: true }),
    }),
  /** The confirmed answers' examples, and those no reference case is kept for. */
  verified: (projectId: string) =>
    request<{ verified: { id: string; question_id: string }[]; unpaired: string[] }>(
      `${base(projectId)}/verified`,
    ),
  verify: (projectId: string, questionId: string) =>
    request<Question>(`${base(projectId)}/questions/${encodeURIComponent(questionId)}/verify`, {
      method: 'POST',
    }),
  /** A reply asks its question again, with the model it was asked with. */
  reply: (projectId: string, questionId: string, reply: ClarifyReply) =>
    request<Question>(`${chat(projectId)}/questions/${encodeURIComponent(questionId)}/reply`, {
      method: 'POST',
      body: JSON.stringify({ ...reply, response_language: locale() }),
    }),
};

/** What a person fixes from an answer (application/knowledge/answer_fix.py Kind). */
export type FixKind = 'term' | 'synonym' | 'metric' | 'rule' | 'meaning';

/** A fix's form as Claude filled it: changes for the draft, or none for the person. */
export type FixDraft = {
  kind: FixKind;
  changes: Change[];
  said: string;
  refused?: string;
  /** The kind that fits instead, when this one has nothing to fix. */
  suggested?: FixKind | null;
  /** What it had read of the documents: sent back with its words, which may be theirs. */
  read_with?: string[];
};

/** The screen's language as the API names languages (ko, en, ja); none for another. */
function screenLanguage(): 'ko' | 'en' | 'ja' | undefined {
  const said = (i18n.resolvedLanguage ?? i18n.language ?? '').slice(0, 2);
  return said === 'ko' || said === 'en' || said === 'ja' ? said : undefined;
}
