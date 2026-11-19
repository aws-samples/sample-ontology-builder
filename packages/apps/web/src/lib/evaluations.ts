import { request } from './api';
import type { components } from './api/schema.gen';
import type { Change } from './knowledge';

type Schemas = components['schemas'];
export type ReferenceCase = Schemas['ReferenceCase'];
export type ReferenceInput = Pick<Schemas['ReferenceInput'], 'title' | 'question' | 'checks'> &
  Partial<Omit<Schemas['ReferenceInput'], 'title' | 'question' | 'checks'>>;
export type EvaluationCheck = Schemas['EvaluationCheck'];
export type EvaluationRun = Schemas['EvaluationRunPage'];
export type EvaluationSummary = Schemas['EvaluationSummary'];
export type EvaluationAnswer = Schemas['EvaluationAnswer'];
export type EvaluationReceipt = Pick<
  Schemas['ApplyReading'],
  'evaluation_id' | 'evaluation_revision' | 'acknowledge_unverified'
>;
export type EvaluationOutcome = Schemas['ReferenceResult']['change'];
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
    category: case_.category,
    subcategory: case_.subcategory,
    difficulty: case_.difficulty,
    observed_outcome: case_.observed_outcome,
    observed_sql: case_.observed_sql,
    origin_document: case_.origin_document,
    source_location: case_.source_location,
    accepts_clarification: case_.accepts_clarification,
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
  cases: (id: string, params: { before?: string; words?: string; archived?: boolean } = {}) => {
    const query = new URLSearchParams(
      Object.entries(params)
        .filter(([, v]) => !!v)
        .map(([k, v]) => [k, String(v)]),
    );
    return request<{
      cases: ReferenceCase[];
      next?: string | null;
      total?: number;
      /** Of these, the cases kept from a confirmed answer whose example was taken away. */
      unpaired?: string[];
    }>(`${root(id)}/cases${query.size ? `?${query}` : ''}`);
  },
  case: (id: string, caseId: string) =>
    request<ReferenceCase>(`${root(id)}/cases/${encodeURIComponent(caseId)}`),
  revisions: (id: string, caseId: string, before = '') =>
    request<{ cases: ReferenceCase[]; next?: string | null }>(
      `${root(id)}/cases/${encodeURIComponent(caseId)}/revisions${before ? `?before=${before}` : ''}`,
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
  run: (id: string, run: string, offset = 0, outcome?: EvaluationOutcome) => {
    const query = new URLSearchParams();
    if (offset) query.set('offset', String(offset));
    if (outcome) query.set('outcome', outcome);
    return request<EvaluationRun>(
      `${root(id)}/runs/${encodeURIComponent(run)}${query.size ? `?${query}` : ''}`,
    );
  },
  latest: (id: string, token: string) =>
    request<EvaluationRun | null>(`${root(id)}/latest?token=${encodeURIComponent(token)}`),
  cancel: (id: string, run: string) =>
    request<EvaluationSummary>(`${root(id)}/runs/${encodeURIComponent(run)}/cancel`, {
      method: 'POST',
    }),
  resume: (id: string, run: string) =>
    request<EvaluationSummary>(`${root(id)}/runs/${encodeURIComponent(run)}/resume`, {
      method: 'POST',
    }),
  intended: (id: string, run: string, caseId: string, revision: number, reason: string) =>
    request<EvaluationSummary>(
      `${root(id)}/runs/${encodeURIComponent(run)}/results/${encodeURIComponent(caseId)}/intended`,
      { method: 'POST', body: JSON.stringify({ revision, reason }) },
    ),
  start: (id: string, input: StartEvaluation) =>
    request<EvaluationSummary>(`${root(id)}/runs`, {
      method: 'POST',
      body: JSON.stringify(input),
    }),
};
