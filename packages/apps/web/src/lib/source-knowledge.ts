import type { Words } from './display-text';
import { useQuery } from '@tanstack/react-query';
import { request } from './api';
import { useRealtimeQuery } from './useRealtime';

export type SourceRevision = {
  document_id: string;
  analysis_version: number;
  content_version: number | null;
  source_version: string;
  original_family: string;
  name: string;
  scope: Record<string, string>;
  fingerprint: string;
  coverage?: {
    state: string;
    segments_total: number;
    grounded_segments: number[];
    failed_batches: number;
  };
};
export type SourceNode = {
  id: string;
  kind: 'concept' | 'entity' | 'statement';
  label: string;
  description: string;
  concept: string;
  canonical_iri: string;
  mapping_basis: string;
  evidence_count: number;
  source: SourceRevision;
  page: number;
  basis: 'source';
  /** Its label and description in the project's other languages (prepared with its analysis). */
  i18n?: Record<string, Words>;
};
export type SourceEdge = {
  id: string;
  subject: string;
  object: string;
  predicate: string;
  label: string;
  evidence_count: number;
  source: SourceRevision;
  page: number;
  i18n?: Record<string, Words>;
};
export type SourceGraphPage = {
  graph_revision: string;
  canonical_version: number | null;
  has_usable_knowledge: boolean;
  indexed: { documents: number; nodes: number; edges: number };
  source_revisions: SourceRevision[];
  nodes: SourceNode[];
  edges: SourceEdge[];
  next: string | null;
};

export const sourceKnowledgeKey = (project: string) => ['source-knowledge', project] as const;
const root = (project: string) => `/projects/${encodeURIComponent(project)}/knowledge/source-graph`;
function attachSources<
  T extends { nodes: SourceNode[]; edges: SourceEdge[]; source_revisions?: SourceRevision[] },
>(data: T): T {
  const sources = new Map(
    (data.source_revisions ?? []).map((source) => [
      `${source.document_id}:${source.analysis_version}`,
      source,
    ]),
  );
  const attach = <Item extends SourceNode | SourceEdge>(item: Item): Item => {
    if (item.source) return item;
    const reference = item as Item & { source_ref: string; analysis_version: number };
    const source = sources.get(`${reference.source_ref}:${reference.analysis_version}`);
    if (!source) throw new Error('Source revision is unavailable. Reload the graph.');
    return { ...item, source };
  };
  return { ...data, nodes: (data.nodes ?? []).map(attach), edges: (data.edges ?? []).map(attach) };
}
export const sourceKnowledgeApi = {
  neighbors: async (project: string, node: SourceNode) =>
    attachSources(
      await request<{
        nodes: SourceNode[];
        edges: SourceEdge[];
        more: boolean;
        source_revisions: SourceRevision[];
      }>(
        `${root(project)}/neighbors?document_id=${encodeURIComponent(node.source.document_id)}&version=${node.source.analysis_version}&node=${encodeURIComponent(node.id)}`,
      ),
    ),
  page: async (project: string, cursor = '', signal?: AbortSignal) =>
    attachSources(
      await request<SourceGraphPage>(`${root(project)}?cursor=${encodeURIComponent(cursor)}`, {
        signal,
      }),
    ),
  evidence: (project: string, node: SourceNode) =>
    request<{
      document_id: string;
      analysis_version: number;
      content_version: number | null;
      evidence: { segment: number; quote: string; start: number; end: number }[];
      mapping?: { concept: string; label: string; basis: 'reviewed' };
    }>(
      `${root(project)}/evidence?document_id=${encodeURIComponent(node.source.document_id)}&version=${node.source.analysis_version}&page=${node.page}&node=${encodeURIComponent(node.id)}`,
    ),
};
export function useSourceKnowledge(project: string, enabled = true, cursor = '') {
  useRealtimeQuery(project, 'document', sourceKnowledgeKey(project), '', enabled, false);
  return useQuery({
    queryKey: [...sourceKnowledgeKey(project), cursor],
    queryFn: ({ signal }) => sourceKnowledgeApi.page(project, cursor, signal),
    enabled,
    retry: false,
    staleTime: 2000,
    refetchInterval: enabled && !cursor ? 5000 : false,
  });
}
