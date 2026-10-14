import { request } from './api';
import type { components } from './api/schema.gen';

export type EvidenceReport = components['schemas']['EvidenceReport'];
export type DefinitionEvidence = components['schemas']['DefinitionEvidence'];
export type SourcesPage = components['schemas']['SourcesPage'];
export type RetainDefinition = components['schemas']['RetainDefinition'];

const root = (project: string) => `/projects/${project}/knowledge/evidence`;
export const evidenceApi = {
  list: (project: string, all: boolean, start = 0, basis?: EvidenceReport) => {
    const params = new URLSearchParams({ needs_review: String(!all), start: String(start) });
    if (basis) {
      params.set('version', String(basis.version));
      params.set('revision', String(basis.source_revision));
    }
    return request<EvidenceReport>(`${root(project)}?${params}`);
  },
  sources: (project: string, target: string, basis: EvidenceReport, start = 0) =>
    request<SourcesPage>(
      `${root(project)}/sources?${new URLSearchParams({
        target,
        version: String(basis.version),
        revision: String(basis.source_revision),
        start: String(start),
      })}`,
    ),
  retain: (project: string, body: RetainDefinition) =>
    request(`${root(project)}/retain`, { method: 'POST', body: JSON.stringify(body) }),
};
