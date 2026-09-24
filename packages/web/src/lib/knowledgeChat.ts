import { request } from './api';
import type { Change } from './knowledge';

// A conversation with the knowledge steward. Mirrors knoria_api/chat_store.py.

export type ChatCheck = {
  label: string;
  sql: string;
  columns: string[];
  rows: (string | null)[][];
  error: string;
};

export type ChatProposal = { summary: string; changes: Change[]; change_id: string | null };

export type ChatMessage = {
  role: 'user' | 'assistant';
  text: string;
  at: string;
  checks: ChatCheck[];
  proposal: ChatProposal | null;
};

export type KnowledgeChat = {
  id: string;
  title: string;
  status: 'idle' | 'thinking' | 'failed';
  error: string;
  about: { question_id: string; question: string; reading: string } | null;
  messages: ChatMessage[];
  knowledge_version: number | null;
  updated_at: string;
};

const base = (projectId: string) => `/projects/${encodeURIComponent(projectId)}/knowledge/chats`;
const one = (projectId: string, id: string) => `${base(projectId)}/${encodeURIComponent(id)}`;

export const chatApi = {
  list: (projectId: string) => request<{ chats: KnowledgeChat[] }>(base(projectId)),
  get: (projectId: string, id: string) => request<KnowledgeChat>(one(projectId, id)),
  start: (projectId: string, message: string, questionId?: string) =>
    request<KnowledgeChat>(base(projectId), {
      method: 'POST',
      body: JSON.stringify({ message, question_id: questionId ?? null }),
    }),
  send: (projectId: string, id: string, message: string) =>
    request<KnowledgeChat>(`${one(projectId, id)}/messages`, {
      method: 'POST',
      body: JSON.stringify({ message }),
    }),
  /** The steward's proposal in message `index` becomes a pending change set. */
  accept: (projectId: string, id: string, index: number) =>
    request<KnowledgeChat>(`${one(projectId, id)}/messages/${index}/accept`, { method: 'POST' }),
};
