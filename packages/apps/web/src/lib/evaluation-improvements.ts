import { request } from './api';
import type { components } from './api/schema.gen';
type S = components['schemas'];
export type ImprovementProposal = S['Proposal'];
export type ImprovementReport = S['ReportPage'];
export type ImprovementCandidate = S['IndependentCandidate'];
const root = (p: string) => `/projects/${encodeURIComponent(p)}/evaluations/improvements`;
const post = <T>(path: string, body: unknown) =>
  request<T>(path, { method: 'POST', body: JSON.stringify(body) });
export const improvementApi = {
  report: (p: string, run: string, offset = 0, after = '') =>
    request<ImprovementReport>(
      `${root(p)}/runs/${encodeURIComponent(run)}?${new URLSearchParams({
        offset: String(offset),
        proposal_after: after,
      })}`,
    ),
  history: (p: string, id: string) =>
    request<ImprovementProposal[]>(`${root(p)}/proposals/${encodeURIComponent(id)}/history`),
  evidence: (p: string, id: string) =>
    request<{ name: string; version: number; quotes: { quote: string; segment: number }[] }[]>(
      `${root(p)}/proposals/${encodeURIComponent(id)}/evidence`,
    ),
  documents: (p: string, words: string, after = '') =>
    request<{ documents: { id: string; name: string }[]; next?: string }>(
      `${root(p)}/documents?${new URLSearchParams({ words, after })}`,
    ),
  candidates: (p: string, doc: string, cursor = '') =>
    request<S['CandidatePage']>(
      `${root(p)}/candidates?${new URLSearchParams({ document_id: doc, cursor })}`,
    ),
  draft: (p: string, body: S['DraftInput']) =>
    post<ImprovementProposal>(`${root(p)}/proposals`, body),
  proposal: (p: string, id: string) =>
    request<ImprovementProposal>(`${root(p)}/proposals/${encodeURIComponent(id)}`),
  decide: (p: string, id: string, body: S['DecisionInput']) =>
    post<ImprovementProposal>(`${root(p)}/proposals/${encodeURIComponent(id)}/decision`, body),
  rebase: (p: string, id: string, revision: number, run: string) =>
    post<ImprovementProposal>(`${root(p)}/proposals/${encodeURIComponent(id)}/rebase`, {
      revision,
      run_id: run,
    }),
  quote: (p: string, id: string, scan: number, usd: number) =>
    request<S['VerificationQuote']>(
      `${root(p)}/proposals/${encodeURIComponent(id)}/quote?max_scan_bytes=${scan}&max_model_usd=${usd}`,
    ),
  verify: (p: string, id: string, body: S['VerifyInput']) =>
    post<ImprovementProposal>(`${root(p)}/proposals/${encodeURIComponent(id)}/verify`, body),
  verification: (p: string, id: string) =>
    request<S['VerificationStatus']>(`${root(p)}/proposals/${encodeURIComponent(id)}/verification`),
  apply: (p: string, id: string, body: S['ImprovementApplyInput']) =>
    post<ImprovementProposal>(`${root(p)}/proposals/${encodeURIComponent(id)}/apply`, body),
  diagnose: (p: string, run: string, body: S['ModelInput']) =>
    post<Record<string, unknown>>(
      `${root(p)}/runs/${encodeURIComponent(run)}/model-diagnosis`,
      body,
    ),
};
