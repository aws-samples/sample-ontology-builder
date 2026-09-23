import { request } from './api';

export type Role = 'owner' | 'editor' | 'viewer';

export type Project = {
  id: string;
  name: string;
  description: string;
  created_at: string;
  updated_at: string;
  role: Role;
};

export type ProjectInput = { name: string; description: string };

export const projectsApi = {
  list: () => request<{ projects: Project[] }>('/projects'),
  get: (id: string) => request<Project>(`/projects/${encodeURIComponent(id)}`),
  create: (input: ProjectInput) =>
    request<Project>('/projects', { method: 'POST', body: JSON.stringify(input) }),
};
