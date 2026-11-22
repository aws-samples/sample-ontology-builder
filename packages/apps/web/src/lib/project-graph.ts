import { request } from './api';

export type GraphProof = {
  kind: 'source' | 'project' | 'database';
  document_id: string;
  analysis_version: number | null;
  knowledge_version: number | null;
  segment: number | null;
  quote?: string;
  source_unit: string;
};
export type ProjectGraphNode = {
  id: string;
  origin_id: string;
  kind: string;
  label: string;
  description: string;
  scope?: Record<string, string>;
  source_type: 'document' | 'web' | 'database';
  applied: boolean;
  provenance: GraphProof[];
  properties: Record<string, string | number | boolean | null>;
};
export type ProjectGraphLink = {
  id: string;
  subject: string;
  object: string;
  kind: string;
  label: string;
  judgment: 'confirmed' | 'candidate' | 'distinct';
  /** Why it is a link (a node's own read gives it): `same-concept-and-name` for documents'
   * namesakes not yet decided, `person-decision` for an editor's word on them. */
  basis?: string;
};
/** An editor's word on two documents' namesakes: one thing, two, or undecided again. */
export type IdentityJudgment = 'confirmed' | 'distinct' | 'open';

export type ProjectGraphRead = {
  filters?: { origin: string; perspective: string; kind: string; query: string };
  basis: { manifest: string; knowledge_version: number | null; graph_revision: string };
  nodes: ProjectGraphNode[];
  focus?: ProjectGraphNode;
  context: ProjectGraphNode[];
  links: ProjectGraphLink[];
  counts: Record<string, number>;
  total: number;
  next: number | null;
};

/** A node of a document's connections, in brief. */
export type ConnectionNode = { id: string; kind: string; label: string; text?: string };

/** One reason two documents are connected (core.project_graph.document_links). */
export type ConnectionReason =
  | { kind: 'shared_data'; data: ConnectionNode; other: ConnectionNode[] }
  | {
      kind: 'namesake';
      own: ConnectionNode;
      other: ConnectionNode[];
      judgment: 'confirmed' | 'candidate';
    }
  | {
      kind: 'term';
      own: ConnectionNode;
      other: ConnectionNode[];
      /** Its words compared as written: whether a different wording means otherwise is
       * the reader's to judge. */
      wording: 'same' | 'different';
    };

export type DocumentConnections = {
  basis: { manifest: string; knowledge_version: number | null };
  document: { id: string; node: string };
  /** The data its words were tied to (a key, a code or a term matched), each with how,
   * and the other documents tied to it too. */
  data: (ConnectionNode & {
    description: string;
    via: {
      own: ConnectionNode;
      relation: string;
      judgment: 'confirmed' | 'candidate';
      basis: string;
      evidence: { segment: number; quote: string } | null;
    }[];
    documents: string[];
  })[];
  documents: {
    document_id: string;
    name: string;
    node: string;
    /** A term worded otherwise among its reasons: shown first. */
    differs: boolean;
    reasons: ConnectionReason[];
  }[];
};

const root = (project: string) =>
  `/projects/${encodeURIComponent(project)}/knowledge/project-graph`;
export const projectGraphApi = {
  read: (project: string, params: Record<string, string | number> = {}, signal?: AbortSignal) =>
    request<ProjectGraphRead>(
      `${root(project)}?${new URLSearchParams(
        Object.entries(params).map(([key, value]) => [key, String(value)]),
      )}`,
      { signal },
    ),
  /** What one document is connected to: the data it names, and the documents naming
   * the same data, things or terms. */
  documentConnections: (project: string, document: string, signal?: AbortSignal) =>
    request<DocumentConnections>(`${root(project)}/documents/${encodeURIComponent(document)}`, {
      signal,
    }),
  /** An editor's word on two documents' namesakes: one thing, two, or undecided again. */
  decideIdentity: (
    project: string,
    body: { subject: string; object: string; judgment: IdentityJudgment },
  ) =>
    request<{ decision: unknown }>(`${root(project)}/identities`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  refresh: (project: string, offset = 0, batch = '') =>
    request<{ next: number | null; completed: number; reused: number; batch: string }>(
      `${root(project)}/refresh`,
      {
        method: 'POST',
        body: JSON.stringify({ offset, limit: 8, batch }),
      },
    ),
};
