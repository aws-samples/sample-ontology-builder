import { request } from './api';

export type Dimension = { table: string; column: string; label: string; time_grain: string | null };
export type Measure = { metric: string | null; label: string; divide_by: string | null };

export type Answer = {
  question: string;
  status: 'answered' | 'not_answerable' | 'failed';
  spec: {
    measures: Measure[];
    dimensions: Dimension[];
    period: { start: string; end: string } | null;
    reason: string;
  } | null;
  sql: string;
  columns: string[];
  rows: (string | null)[][];
  notes: string[];
  message: string;
  knowledge_version: number;
  elapsed_ms: Record<string, number>;
  scanned_bytes: number;
};

export type Question = {
  id: string;
  question: string;
  asked_at: string;
  finished_at: string | null;
  status: 'running' | 'answered' | 'not_answerable' | 'failed';
  answer: Answer | null;
  error: string;
};

const base = (projectId: string) => `/projects/${encodeURIComponent(projectId)}/questions`;

export const questionsApi = {
  list: (projectId: string) => request<{ questions: Question[] }>(base(projectId)),
  get: (projectId: string, id: string) =>
    request<Question>(`${base(projectId)}/${encodeURIComponent(id)}`),
  ask: (projectId: string, question: string) =>
    request<Question>(base(projectId), { method: 'POST', body: JSON.stringify({ question }) }),
};
