import i18n, { locale } from '../i18n';
import { request } from './api';
import { invocationsOf, invokeRuntime, runtimeSession } from './agentcore';
import type { AnswerEvent, Following } from './answerStream';
import type { ClarifyReply, Question } from './questions';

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
  progress?: {
    sequence: number;
    phase: 'understand' | 'knowledge' | 'documents' | 'query' | 'review' | 'compose' | 'wait';
    call_id: string;
    stage: string;
    step: string;
  }[];
  withheld: string;
};

export type AgentConnection = 'connecting' | 'live' | 'disconnected' | 'closed';

type Receipt = { turn: AgentTurn; question: Question };
let enabled = false;
let url = invocationsOf('answerer', undefined);
export function setAgentChat(arn: string | undefined, on: boolean | undefined) {
  url = invocationsOf('answerer', arn);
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

const base = (project: string) => `/projects/${encodeURIComponent(project)}/chat`;

export const agentTurns = {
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

const connected = new Map<string, Promise<void>>();

export function resumeAgent(project: string, question: Question, following: Following) {
  const key = `${project}/${question.id}`;
  const existing = connected.get(key);
  if (existing) return existing;
  let completed = false;
  following.accepted?.(question);
  following.connection?.(question, 'connecting');
  const connection = invokeRuntime<AnswerEvent>(
    url,
    runtimeSession('answerer', project),
    { action: 'agent_run', project_id: project, turn_id: question.id },
    (event) => {
      following.connection?.(question, 'live');
      if (event.type === 'agent_turn') following.agent?.(event.turn);
      else if (event.type === 'progress' || event.type === 'result_ready') following.live?.(event);
      else if (event.type === 'stage' || event.type === 'answer')
        following.changed(question, event);
      else if (event.type === 'done') completed = true;
    },
    i18n.t('project:page.answererUnreachable'),
  )
    .then(() => {
      if (!completed) throw new Error(i18n.t('project:page.answererUnreachable'));
      following.connection?.(question, 'closed');
    })
    .catch((error: unknown) => {
      following.connection?.(question, 'disconnected');
      throw error;
    })
    .finally(() => {
      connected.delete(key);
      following.ended(question);
    });
  connected.set(key, connection);
  return connection;
}

export async function askAgent(
  input: {
    projectId: string;
    question: string;
    conversationId: string | null;
    modelId?: string;
    replyTo?: string;
    reply?: ClarifyReply;
  },
  following: Following,
): Promise<Question> {
  // The durable turn is accepted before the runtime connection starts. Reconnecting
  // invokes that turn ID, never submits another question.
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
    }),
  });
  following.agent?.(received.turn);
  void resumeAgent(input.projectId, received.question, following).catch(() => {
    // connection('disconnected') made this visible; the durable turn remains readable.
  });
  return received.question;
}
