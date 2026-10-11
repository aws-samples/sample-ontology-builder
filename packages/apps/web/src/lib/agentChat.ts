import i18n from '../i18n';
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
  withheld: string;
};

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

export function resumeAgent(project: string, question: Question, following: Following) {
  following.accepted?.(question);
  return invokeRuntime<AnswerEvent>(
    url,
    runtimeSession('answerer', project),
    { action: 'agent_run', project_id: project, turn_id: question.id },
    (event) => {
      if (event.type === 'agent_turn') following.agent?.(event.turn);
      else if (event.type === 'stage' || event.type === 'answer')
        following.changed(question, event);
    },
    i18n.t('project:page.answererUnreachable'),
  ).finally(() => following.ended(question));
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
      question: input.question,
      conversation_id: input.conversationId,
      model_id: input.modelId,
      reply_to: input.replyTo ?? '',
      reply: input.reply ?? null,
    }),
  });
  following.agent?.(received.turn);
  void resumeAgent(input.projectId, received.question, following).catch(() => {
    // The turn remains readable; the conversation offers resume if this connection failed.
  });
  return received.question;
}
