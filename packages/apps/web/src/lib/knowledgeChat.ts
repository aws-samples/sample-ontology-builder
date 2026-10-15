import i18n, { locale } from '../i18n';
import { invocationsOf, invokeRuntime, runtimeSession } from './agentcore';
import { request } from './api';
import type { Change, Impact } from './knowledge';

// A conversation with the knowledge steward. Mirrors application/knowledge/chat_store.py; turns are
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

let invocations = invocationsOf('steward', undefined);

/**
 * Where turns are sent: the deployed runtime by its ARN, through CloudFront; locally the
 * agent itself (`mise run steward-live`), which serves `/invocations`.
 */
export function setStewardRuntime(arn: string | undefined) {
  invocations = invocationsOf('steward', arn);
}

/** The events of a streamed turn (agentcore.ts reads them). */
export async function talk(input: TurnInput, onEvent: (event: TurnEvent) => void) {
  await invokeRuntime<TurnEvent>(
    invocations,
    runtimeSession('steward', input.projectId),
    {
      project_id: input.projectId,
      message: input.message,
      response_language: locale(),
      chat_id: input.chatId ?? null,
      about: input.about ? { kind: input.about.kind, id: input.about.id } : null,
    },
    onEvent,
    i18n.t('project:steward.unreachable'),
  );
}

export const chatApi = {
  list: (projectId: string) => request<{ chats: KnowledgeChat[] }>(base(projectId)),
  get: (projectId: string, id: string) => request<KnowledgeChat>(one(projectId, id)),
  /** The proposal in message `index` goes to review: its changes wait, what it replaces is withdrawn. */
  accept: (projectId: string, id: string, index: number) =>
    request<KnowledgeChat>(`${one(projectId, id)}/messages/${index}/accept`, { method: 'POST' }),
  /** An editor applies the proposal in message `index` as one new version. */
  apply: (
    projectId: string,
    id: string,
    index: number,
    review?: Pick<Impact, 'base_version' | 'impact_token'>,
  ) =>
    request<KnowledgeChat>(`${one(projectId, id)}/messages/${index}/apply`, {
      method: 'POST',
      ...(review ? { body: JSON.stringify(review) } : {}),
    }),
};
