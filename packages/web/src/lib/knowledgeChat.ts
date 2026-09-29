import i18n from '../i18n';
import { ApiError, authorization, request, signInAgain } from './api';
import type { Change } from './knowledge';

// A conversation with the knowledge steward. Mirrors knoria_api/chat_store.py; turns are
// answered by the steward agent (knoria_steward), streamed from `/steward/invocations`.

export type ChatCheck = {
  label: string;
  sql: string;
  columns: string[];
  rows: (string | null)[][];
  error: string;
};

export type ChatProposal = {
  summary: string;
  changes: Change[];
  /** Waiting change sets to apply as they are, with it. */
  applies: string[];
  /** Waiting change sets it takes the place of: withdrawn when it is decided. */
  replaces: string[];
  decided: 'review' | 'applied' | null;
  change_id: string | null;
  applied_version: number | null;
};

export type ChatQuestion = {
  question: string;
  header: string;
  options: { label: string; description: string }[];
  multiple: boolean;
};

export type ChatMessage = {
  role: 'user' | 'assistant';
  text: string;
  at: string;
  checks: ChatCheck[];
  proposal: ChatProposal | null;
  /** What the steward asked the person to decide, answered by their next message. */
  questions: ChatQuestion[];
};

export type ChatAbout = { kind: 'question' | 'document' | 'concept'; id: string; title: string };

export type KnowledgeChat = {
  id: string;
  title: string;
  status: 'idle' | 'thinking' | 'failed';
  error: string;
  about: ChatAbout | null;
  messages: ChatMessage[];
  knowledge_version: number | null;
  updated_at: string;
};

/** What one turn shows while it happens. */
export type TurnEvent =
  | { type: 'chat' | 'done'; chat: KnowledgeChat }
  | { type: 'text'; text: string }
  | { type: 'tool'; name: string }
  | { type: 'working' }
  | { type: 'check'; check: ChatCheck }
  | { type: 'error'; message: string; status?: number };

export type TurnInput = {
  projectId: string;
  message: string;
  chatId?: string | null;
  about?: Pick<ChatAbout, 'kind' | 'id'> | null;
};

const base = (projectId: string) => `/projects/${encodeURIComponent(projectId)}/knowledge/chats`;
const one = (projectId: string, id: string) => `${base(projectId)}/${encodeURIComponent(id)}`;

let invocations = '/steward/invocations';

/**
 * Where turns are sent: the deployed runtime by its ARN, through CloudFront; locally the
 * agent itself (`mise run steward-live`), which serves `/invocations`.
 */
export function setStewardRuntime(arn: string | undefined) {
  invocations = arn
    ? `/steward/runtimes/${encodeURIComponent(arn)}/invocations?qualifier=DEFAULT`
    : '/steward/invocations';
}

/**
 * The AgentCore session a turn runs in. A new session starts a new runtime, which takes a
 * while to wake; one session per browser and project keeps it warm across conversations
 * (the conversation itself is named in the payload). It must be 33 characters or more.
 */
function session(projectId: string): string {
  let browser = localStorage.getItem('knoria-steward-browser');
  if (!browser) {
    browser = crypto.randomUUID();
    localStorage.setItem('knoria-steward-browser', browser);
  }
  return `knoria-steward-${projectId}-${browser}`;
}

/**
 * The events of a streamed turn. AgentCore sends each as an SSE `data:` line; a line may
 * arrive split across chunks, so only whole lines are read.
 */
export async function talk(input: TurnInput, onEvent: (event: TurnEvent) => void) {
  const response = await fetch(invocations, {
    method: 'POST',
    headers: {
      'content-type': 'application/json',
      accept: 'text/event-stream',
      'X-Amzn-Bedrock-AgentCore-Runtime-Session-Id': session(input.projectId),
      ...authorization(),
    },
    body: JSON.stringify({
      project_id: input.projectId,
      message: input.message,
      chat_id: input.chatId ?? null,
      about: input.about ? { kind: input.about.kind, id: input.about.id } : null,
    }),
  });
  if (response.status === 401) signInAgain();
  if (!response.ok || !response.body) {
    throw new ApiError(response.status, i18n.t('project:steward.unreachable'));
  }
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let rest = '';
  for (;;) {
    const { value, done } = await reader.read();
    rest += value ?? '';
    const lines = rest.split('\n');
    rest = done ? '' : (lines.pop() ?? '');
    for (const raw of lines) {
      const line = raw.startsWith('data:') ? raw.slice(5).trim() : raw.trim();
      if (!line) continue;
      const event = JSON.parse(line) as TurnEvent;
      if (event.type === 'error') throw new ApiError(event.status ?? 500, event.message);
      onEvent(event);
    }
    if (done) return;
  }
}

export const chatApi = {
  list: (projectId: string) => request<{ chats: KnowledgeChat[] }>(base(projectId)),
  get: (projectId: string, id: string) => request<KnowledgeChat>(one(projectId, id)),
  /** The proposal in message `index` goes to review: its changes wait, what it replaces is withdrawn. */
  accept: (projectId: string, id: string, index: number) =>
    request<KnowledgeChat>(`${one(projectId, id)}/messages/${index}/accept`, { method: 'POST' }),
  /** An editor applies the proposal in message `index` as one new version. */
  apply: (projectId: string, id: string, index: number) =>
    request<KnowledgeChat>(`${one(projectId, id)}/messages/${index}/apply`, { method: 'POST' }),
};
