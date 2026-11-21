import { request } from './api';
import type { KnowledgeLanguage } from './knowledge';

export type Role = 'owner' | 'editor' | 'viewer';

export type Project = {
  id: string;
  name: string;
  description: string;
  created_at: string;
  updated_at: string;
  /** The languages its knowledge is written in, its base first. */
  knowledge_languages: string[];
  /** Whether its audio and video are transcribed (AWS Transcribe) to be analyzed. */
  transcribe_media?: boolean;
  role: Role;
};

export type ProjectInput = {
  name: string;
  /** Left out: a new project's is empty; an edit keeps it. */
  description?: string | null;
  /** Left out: a new project's are every language; an edit keeps them. */
  knowledge_languages?: KnowledgeLanguage[] | null;
  /** Left out: a new project's is on; an edit keeps it. Its owner's to change. */
  transcribe_media?: boolean | null;
};

export const projectsApi = {
  list: (signal?: AbortSignal) => request<{ projects: Project[] }>('/projects', { signal }),
  get: (id: string, signal?: AbortSignal) =>
    request<Project>(`/projects/${encodeURIComponent(id)}`, { signal }),
  create: (input: ProjectInput) =>
    request<Project>('/projects', { method: 'POST', body: JSON.stringify(input) }),
  rename: (id: string, input: ProjectInput) =>
    request<Project>(`/projects/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body: JSON.stringify(input),
    }),
  /** Deletes the project with everything it made; `confirm` is its name, typed again. */
  remove: (id: string, confirm: string) =>
    request<{ id: string; status: 'deleting' }>(`/projects/${encodeURIComponent(id)}`, {
      method: 'DELETE',
      body: JSON.stringify({ confirm }),
    }),
};
