import { request } from './api';
import { locale } from '../i18n';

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

/** A node of a document's connections, in brief: its words in the project's other
 * languages (`i18n`) as its analysis or the knowledge prepared them. */
export type ConnectionNode = {
  id: string;
  kind: string;
  label: string;
  text?: string;
  i18n?: Record<string, { label: string; description: string }>;
};

/** A connection node's words in the screen's language, else its own. */
export function briefText(
  node: ConnectionNode,
  language: string = locale(),
): { label: string; text: string } {
  const form = node.i18n?.[language];
  return { label: form?.label || node.label, text: form?.description || node.text || '' };
}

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
       * the reader's to judge, or the model's once someone asks (`meaning`). */
      wording: 'same' | 'different';
      meaning?: TermMeaning | null;
    };

/** An item's words in the project's other languages, by language, as the API sends them. */
type Forms = Record<string, { label: string; description: string }>;

/** A definition's word and meaning (or a metric's name), as the reader reads them. */
export function formsText(
  item: { i18n?: Forms },
  own: { label: string; description?: string },
  language: string = locale(),
): { label: string; description: string } {
  const form = item.i18n?.[language];
  return {
    label: form?.label || own.label,
    description: form?.description || own.description || '',
  };
}

/** Whether two documents' definitions of a term mean the same, as the model read them. */
export type TermMeaning = { verdict: 'same' | 'different' | 'unclear'; reason: string };

/** A definition of the document as compared with the data's metrics when it was read. */
export type DefinitionCompared = {
  word: string;
  meaning: string;
  /** Its word (label) and meaning (description) in the project's other languages. */
  i18n?: Forms;
  quote: string;
  compared: {
    metric: string;
    label: string;
    /** The metric's name in the project's other languages. */
    i18n?: Forms;
    verdict: 'different' | 'equivalent' | 'pending';
    reason: string;
  }[];
  /** A person's terms of the same word kept in the knowledge, of another meaning. */
  terms: string[];
  status: 'open' | 'adopted' | 'rejected' | 'separate';
  case_state: string;
};

export type WeightChoice = 'once' | 'each' | 'clear';
export type WeightQuestion = {
  kind: 'repeat_weight';
  subject: string;
  group: string;
  candidate?: string;
  token?: string;
  current?: 'once' | 'each' | '';
  previous?: 'once' | 'each';
};

/** What the case a document works out comes to by its own rule, and the number it writes. */
export type ExampleApart = { kind: 'example_apart'; by_rule: string; written: string };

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
  /** Its definitions as compared with the data's metrics, defined otherwise first. */
  metrics: DefinitionCompared[];
  calculation_review?: {
    word: string;
    quote: string;
    questions: ({ kind: 'missing'; ask: string } | ExampleApart | WeightQuestion)[];
  }[];
};

/** Why a document is about a table or a metric (document_links.documents_about). */
export type DataReason = {
  kind: 'row' | 'describes' | 'term' | 'concept';
  data?: ConnectionNode;
  own: ConnectionNode | null;
  evidence: { segment: number; quote: string } | null;
};

/** The documents about one table or metric, and of a metric how each compared. */
export type DataConnections = {
  node: string;
  documents: {
    document_id: string;
    name: string;
    node: string;
    reasons: DataReason[];
    compared?: {
      word: string;
      meaning: string;
      i18n?: Forms;
      verdict: 'different' | 'equivalent' | 'pending';
      reason: string;
    }[];
  }[];
};

/** The project's documents and the data they name as one map (document_map). */
export type DocumentMap = {
  documents: { document_id: string; node: string; name: string; differs: boolean }[];
  data: (ConnectionNode & { documents: string[] })[];
  links: {
    a: string;
    b: string;
    kinds: Partial<Record<'shared_data' | 'namesake' | 'term_same' | 'term_different', number>>;
    differs: boolean;
  }[];
  truncated: boolean;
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
  decideWeight: (
    project: string,
    document: string,
    body: { candidate: string; token: string; choice: WeightChoice },
  ) =>
    request<{ choice: WeightChoice }>(
      `${root(project)}/documents/${encodeURIComponent(document)}/weight`,
      {
        method: 'POST',
        body: JSON.stringify(body),
      },
    ),
  documentConnections: (
    project: string,
    document: string,
    language: string,
    signal?: AbortSignal,
  ) =>
    request<DocumentConnections>(
      `${root(project)}/documents/${encodeURIComponent(document)}?language=${language}`,
      { signal },
    ),
  /** The project's documents and the data they name as one map. */
  documentMap: (project: string, signal?: AbortSignal) =>
    request<DocumentMap>(`${root(project)}/documents`, { signal }),
  /** The documents about one table or one metric of the active knowledge. */
  dataConnections: (
    project: string,
    of: { table: string } | { metric: string },
    signal?: AbortSignal,
  ) => request<DataConnections>(`${root(project)}/data?${new URLSearchParams(of)}`, { signal }),
  /** Asks whether this document's and another's definitions of a term mean the same. */
  compareMeaning: (
    project: string,
    document: string,
    body: { other: string; term: string; language: string; own?: string; theirs?: string },
  ) =>
    request<{ meaning: TermMeaning }>(
      `${root(project)}/documents/${encodeURIComponent(document)}/meanings`,
      { method: 'POST', body: JSON.stringify(body) },
    ),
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
