import i18n, { locale } from '../i18n';
import { request } from './api';
import { invocationsOf, invokeRuntime, runtimeSession } from './agentcore';
import type { AnswerEvent, Following } from './answerStream';
import { stepMs, type LiveEvent, type ProgressEvent } from './agentProgress';
import type { components } from './api/schema.gen';
import type { ClarificationBatchItem, ClarifyReply, Question } from './questions';
import { beginResponseTiming } from './responseTiming';
import { observeCalculationPreview } from './calculation-preview-clock';

/** A passage a document answer cites, as its reader may see it (agent_models.DocumentPassage). */
export type DocumentPassage = components['schemas']['DocumentPassage'];

/** Complete answer sections checked against the references read by this turn. */
export type PublishedAnswerSection = {
  id: string;
  index: number;
  text: string;
  kinds: ('source' | 'project' | 'calculation')[];
  references: {
    id: string;
    kind: 'source' | 'project' | 'calculation';
    document_id?: string;
    /** Source graph references may name more than one underlying document. */
    documents?: string[];
    sources?: { document_id: string }[];
  }[];
};

/** The current, permission-filtered calculation intentions; each snapshot replaces all. */
export type CurrentCalculation = {
  question_id: string;
  revision: number;
  attempt: number;
  stage: string;
  step: string;
  measures: string[];
  groups: string[];
  filters: string[];
  relationships: string[];
  period: string;
};

export type AgentTurn = {
  id: string;
  conversation_id: string;
  status: 'queued' | 'running' | 'waiting' | 'completed' | 'cancelled' | 'failed';
  cancel_requested: boolean;
  created_at: string;
  finished_at: string | null;
  model_id: string;
  calls: { id: string; name: string; status: string; elapsed_ms: number }[];
  question_ids: string[];
  model_calls: number;
  input_tokens: number;
  output_tokens: number;
  model_usd: number | null;
  revision?: number;
  draft?: string;
  /** Cumulative, stable sections in the question's response language. */
  published_sections?: PublishedAnswerSection[];
  progress?: {
    sequence: number;
    phase: 'understand' | 'knowledge' | 'documents' | 'query' | 'review' | 'compose' | 'wait';
    call_id: string;
    stage: string;
    step: string;
  }[];
  /** Stored, scoped detailed history for completed turns opened again later. */
  progress_detail?: ProgressEvent | null;
  withheld: string;
  /** What the turn told the person as it worked, kept after it ends (narration lines). */
  narration?: {
    sequence: number;
    source: 'agent' | 'host';
    kind: string;
    text: string;
    /** When it was said (server clock, as the steps' `started_at`); absent on older turns. */
    at?: string | null;
  }[];
  /** The document passages its ended answer cites, of documents its reader may see now. */
  document_evidence?: DocumentPassage[];
  current_plans?: CurrentCalculation[];
  /** Authoritative current preview IDs, replaced by each turn snapshot. */
  calculation_previews?: {
    part_id: string;
    call_id: string;
    preview_id: string;
    ready_at: string;
  }[];
};

export type AgentConnection = 'connecting' | 'live' | 'disconnected' | 'closed';

type Receipt = { turn: AgentTurn; question: Question };
let enabled = false;
let deployed = false;
let url = invocationsOf('answerer', undefined);
export function setAgentChat(arn: string | undefined, on: boolean | undefined) {
  url = invocationsOf('answerer', arn);
  deployed = arn !== undefined;
  enabled = on === true;
}
export const agentChat = () => enabled;
export const turnActive = (turn: AgentTurn) =>
  ['queued', 'running', 'waiting'].includes(turn.status);

/** A slow initial list read cannot erase newer streamed text or an accepted turn. */
export function mergeTurns(incoming: AgentTurn[], kept: AgentTurn[]): AgentTurn[] {
  const turns = new Map(kept.map((turn) => [turn.id, turn]));
  for (const turn of incoming) {
    const previous = turns.get(turn.id);
    if (!turn.withheld && previous && (previous.revision ?? 0) > (turn.revision ?? 0)) continue;
    turns.set(turn.id, turn);
  }
  return [...turns.values()];
}

/** How long one wake is good for: a worker with nothing to answer is kept some minutes. */
const WAKE_HOLDS_MS = 5 * 60_000;
const woken = new Map<string, number>();

/**
 * Starts the deployed answerer and its question worker before a question needs them: a
 * session's first question waited for both. One that fails is no loss (the question starts
 * them itself), so nothing is said of it. A runtime run locally does not sleep.
 */
export function wakeAgent(project: string) {
  if (!deployed || Date.now() - (woken.get(project) ?? -Infinity) < WAKE_HOLDS_MS) return;
  woken.set(project, Date.now());
  void invokeRuntime(
    url,
    runtimeSession('answerer', project),
    { action: 'wake', project_id: project },
    () => {},
    '',
  ).catch(() => woken.delete(project));
}

const base = (project: string) => `/projects/${encodeURIComponent(project)}/chat`;

export const agentTurns = {
  availability: (project: string, signal?: AbortSignal) =>
    request<{ busy: boolean }>(`${base(project)}/availability`, { signal, cache: 'no-store' }),
  list: (project: string, conversation: string) =>
    request<{ turns: AgentTurn[] }>(
      `${base(project)}/conversations/${encodeURIComponent(conversation)}/turns`,
    ),
  get: (project: string, turn: string) =>
    request<Receipt>(`${base(project)}/turns/${encodeURIComponent(turn)}`),
  cancel: (project: string, turn: string) =>
    request<Receipt>(`${base(project)}/turns/${encodeURIComponent(turn)}/cancel`, {
      method: 'POST',
    }),
};

/**
 * One stream per turn, however many screens observe it. A screen that comes back while its
 * stream lives (it left the project and returned) is attached to it and told what the
 * stream has said so far: its connection, the latest turn, the current step and the
 * results settled early. A screen that goes calls `leaveAgent`.
 */
type Stream = {
  question: Question;
  done: Promise<void>;
  observers: Set<Following>;
  state: AgentConnection;
  turn?: AgentTurn;
  progress?: { event: ProgressEvent; receivedAt: number };
  ready: LiveEvent[];
  previews: LiveEvent[];
  narration: LiveEvent[];
};
const connected = new Map<string, Map<symbol | undefined, Stream>>();

// A returning observer starts its local clock when it attaches. Advance the
// original event once for this observer without changing what others received.
function replayProgress({ event, receivedAt }: NonNullable<Stream['progress']>): ProgressEvent {
  if (event.finished) return event;
  const now = Date.now();
  return {
    ...event,
    elapsed_ms: stepMs(event, receivedAt, now),
    turn_elapsed_ms: event.turn_elapsed_ms + Math.max(0, now - receivedAt),
  };
}

function attach(stream: Stream, following: Following) {
  if (stream.observers.has(following)) return;
  stream.observers.add(following);
  following.accepted?.(stream.question);
  following.connection?.(stream.question, stream.state);
  if (stream.turn) following.agent?.(stream.turn);
  for (const event of [
    ...stream.narration,
    ...(stream.progress ? [replayProgress(stream.progress)] : []),
    ...stream.ready,
    ...stream.previews,
  ])
    following.live?.(event);
}

/** The screen behind `following` is gone: its stream goes on for the others, and the server. */
export function leaveAgent(following: Following) {
  for (const scopes of connected.values())
    for (const stream of scopes.values()) stream.observers.delete(following);
}

export function resumeAgent(project: string, question: Question, following: Following) {
  if (question.status === 'running') beginResponseTiming(question.id, 'resume');
  const key = `${project}/${question.id}`;
  const scopes = connected.get(key) ?? new Map<symbol | undefined, Stream>();
  const existing = scopes.get(following.accessEpoch);
  if (existing) {
    attach(existing, following);
    return existing.done;
  }
  let completed = false;
  const stream: Stream = {
    question,
    done: Promise.resolve(),
    observers: new Set([following]),
    state: 'connecting',
    ready: [],
    previews: [],
    narration: [],
  };
  const each = (tell: (observer: Following) => void) => [...stream.observers].forEach(tell);
  const state = (next: AgentConnection) => {
    stream.state = next;
    each((o) => o.connection?.(question, next));
  };
  following.accepted?.(question);
  state('connecting');
  let lastSignal = Date.now();
  stream.done = invokeRuntime<AnswerEvent>(
    url,
    runtimeSession('answerer', project),
    { action: 'agent_run', project_id: project, turn_id: question.id },
    (event) => {
      if (stream.state !== 'live') state('live');
      // A long operation can send only keepalives or a stream of text snapshots.
      // Tell the clock the stream is alive without manufacturing progress events.
      const now = Date.now();
      if (event.type === 'progress') lastSignal = now;
      else if (event.type === 'working' || now - lastSignal >= 15_000) {
        lastSignal = now;
        each((o) => o.live?.({ type: 'working', turn_id: question.id }));
      }
      if (event.type === 'agent_turn') {
        stream.turn = event.turn;
        each((o) => o.agent?.(event.turn));
      } else if (
        event.type === 'progress' ||
        event.type === 'result_ready' ||
        event.type === 'calculation_ready' ||
        event.type === 'narration'
      ) {
        if (event.type === 'progress') stream.progress = { event, receivedAt: now };
        else if (event.type === 'narration') {
          if (
            !stream.narration.some((e) => e.type === 'narration' && e.sequence === event.sequence)
          )
            stream.narration.push(event);
        } else if (event.type === 'calculation_ready') {
          observeCalculationPreview(event.question);
          const previous = stream.previews.find(
            (item) => item.type === 'calculation_ready' && item.part_id === event.part_id,
          );
          if (
            !previous ||
            previous.type !== 'calculation_ready' ||
            (event.question.revision ?? 0) >= (previous.question.revision ?? 0)
          )
            stream.previews = [
              ...stream.previews.filter(
                (item) => item.type !== 'calculation_ready' || item.part_id !== event.part_id,
              ),
              event,
            ];
        } else if (
          !stream.ready.some((e) => e.type === 'result_ready' && e.part_id === event.part_id)
        )
          stream.ready.push(event);
        each((o) => o.live?.(event));
      } else if (event.type === 'stage' || event.type === 'answer')
        each((o) => o.changed(question, event));
      else if (event.type === 'done') completed = true;
    },
    i18n.t('project:page.answererUnreachable'),
  )
    .then(() => {
      if (!completed) throw new Error(i18n.t('project:page.answererUnreachable'));
      state('closed');
    })
    .catch((error: unknown) => {
      state('disconnected');
      throw error;
    })
    .finally(() => {
      scopes.delete(following.accessEpoch);
      if (scopes.size === 0) connected.delete(key);
      each((o) => o.ended(question));
    });
  scopes.set(following.accessEpoch, stream);
  connected.set(key, scopes);
  return stream.done;
}

export async function askAgent(
  input: {
    projectId: string;
    question: string;
    conversationId: string | null;
    modelId?: string;
    replyTo?: string;
    reply?: ClarifyReply;
    replyBatch?: ClarificationBatchItem[];
  },
  following: Following,
): Promise<Question> {
  // The durable turn is accepted before the runtime connection starts. Reconnecting
  // invokes that turn ID, never submits another question.
  const started = performance.now();
  const received = await request<Receipt>(`${base(input.projectId)}/turns`, {
    method: 'POST',
    body: JSON.stringify({
      request_id: crypto.randomUUID(),
      response_language: locale(),
      question: input.question,
      conversation_id: input.conversationId,
      model_id: input.modelId,
      reply_to: input.replyTo ?? '',
      reply: input.reply ?? null,
      ...(input.replyBatch ? { reply_batch: input.replyBatch } : {}),
    }),
  });
  beginResponseTiming(received.question.id, 'submit', started);
  // resumeAgent publishes the accepted question synchronously. Keep its reply
  // relationship visible before the new turn can become the latest request.
  void resumeAgent(input.projectId, received.question, following).catch(() => {
    // connection('disconnected') made this visible; the durable turn remains readable.
  });
  following.agent?.(received.turn);
  return received.question;
}
