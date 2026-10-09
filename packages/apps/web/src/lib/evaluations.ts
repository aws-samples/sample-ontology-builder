import { request } from './api';
import type { components } from './api/schema.gen';
import type { Change } from './knowledge';

type Schemas = components['schemas'];
export type ReferenceCase = Schemas['ReferenceCase'];
export type ReferenceInput = Pick<Schemas['ReferenceInput'], 'title' | 'question' | 'checks'> &
  Partial<Omit<Schemas['ReferenceInput'], 'title' | 'question' | 'checks'>>;
export type EvaluationCheck = Schemas['EvaluationCheck'];
export type EvaluationRun = Schemas['EvaluationRun'];
export type EvaluationSummary = Schemas['EvaluationSummary'];
export type EvaluationAnswer = Schemas['EvaluationAnswer'];
export type StartEvaluation = Pick<Schemas['StartEvaluation'], 'case_ids'> &
  Partial<Omit<Schemas['StartEvaluation'], 'case_ids' | 'changes'>> & { changes?: Change[] };

/** Strip server-owned metadata before editing or restoring a reference revision. */
export function referenceInput(case_: ReferenceCase): ReferenceInput {
  return {
    title: case_.title,
    question: case_.question,
    suite: case_.suite,
    checks: case_.checks,
    knowledge_refs: case_.knowledge_refs,
    tables: case_.tables,
    as_of: case_.as_of,
    replies: case_.replies,
    origin_question: case_.origin_question,
    reference_source: case_.reference_source,
    purpose: case_.purpose,
    notes: case_.notes,
    archived: case_.archived,
  };
}

const root = (id: string) => `/projects/${encodeURIComponent(id)}/evaluations`;
export const evaluationKeys = {
  all: (projectId: string) => ['project', projectId, 'evaluations'] as const,
  cases: (projectId: string) => ['project', projectId, 'evaluations', 'cases'] as const,
  runs: (projectId: string) => ['project', projectId, 'evaluations', 'runs'] as const,
  run: (projectId: string, id: string | null) =>
    ['project', projectId, 'evaluations', 'run', id] as const,
};
export const evaluationsApi = {
  cases: (id: string) => request<{ cases: ReferenceCase[] }>(`${root(id)}/cases`),
  revisions: (id: string, caseId: string) =>
    request<{ cases: ReferenceCase[] }>(
      `${root(id)}/cases/${encodeURIComponent(caseId)}/revisions`,
    ),
  save: (id: string, body: ReferenceInput, current?: ReferenceCase) =>
    request<ReferenceCase>(
      `${root(id)}/cases${current ? `/${encodeURIComponent(current.id)}` : ''}`,
      {
        method: current ? 'PUT' : 'POST',
        body: JSON.stringify({ ...body, ...(current ? { revision: current.revision } : {}) }),
      },
    ),
  runs: (id: string) => request<{ runs: EvaluationSummary[] }>(`${root(id)}/runs`),
  run: (id: string, run: string) =>
    request<EvaluationRun>(`${root(id)}/runs/${encodeURIComponent(run)}`),
  start: (id: string, input: StartEvaluation) =>
    request<EvaluationSummary>(`${root(id)}/runs`, {
      method: 'POST',
      body: JSON.stringify(input),
    }),
};
