import type { DocumentRecord } from './documents';
import type { ChangeSet, KnowledgeSnapshot, KnowledgeVersion } from './knowledge';
import type { Source } from './sources';

// The overview reads the whole project at a glance: each source as a card, the concepts
// they feed, what waits for a person, and how the knowledge grew (docs/DESIGN.md).

export type Share = { part: number; whole: number };

export const share = (s: Share) => (s.whole ? s.part / s.whole : 0);

export type SourceCard = {
  id: string;
  name: string;
  kind: Source['kind'];
  status: Source['status'];
  tables: number;
  joins: number;
  /** Metrics whose SQL checked out, of all the source's metrics. */
  metrics: Share;
  /** Tables whose row key was counted unique. */
  keys: Share;
  /** Tables whose rows are a concept's instances or name one. */
  concepts: Share;
};

export function sourceCards(
  sources: Source[],
  snapshot: KnowledgeSnapshot | undefined,
): SourceCard[] {
  return sources.map((source) => {
    const tables = (snapshot?.tables ?? []).filter((t) => t.source_id === source.id);
    const ids = new Set(tables.map((t) => t.id));
    const metrics = (snapshot?.metrics ?? []).filter((m) => ids.has(m.table));
    const bound = new Set(
      (snapshot?.concepts ?? []).flatMap((c) => (c.bindings ?? []).map((b) => b.table)),
    );
    return {
      id: source.id,
      name: source.name,
      kind: source.kind,
      status: source.status,
      tables: tables.length || source.capture?.table_count || 0,
      joins: (snapshot?.joins ?? []).filter((j) => ids.has(j.child_table)).length,
      metrics: { part: metrics.filter((m) => m.status === 'valid').length, whole: metrics.length },
      keys: { part: tables.filter((t) => t.key_verified).length, whole: tables.length },
      concepts: { part: tables.filter((t) => bound.has(t.id)).length, whole: tables.length },
    };
  });
}

export type ConceptRow = {
  name: string;
  label: string;
  tables: number;
  metrics: number;
  relations: number;
  /** Where it comes from: source ids, and document ids naming its instances. */
  sources: string[];
  documents: string[];
  /** Introduced by a document, not found in a database. */
  fromDocument: boolean;
  problems: number;
};

export function conceptRows(
  snapshot: KnowledgeSnapshot | undefined,
  documents: DocumentRecord[],
): ConceptRow[] {
  if (!snapshot) return [];
  const sourceOf = new Map(snapshot.tables.map((t) => [t.id, t.source_id]));
  const relations = snapshot.concept_relations ?? [];
  return (snapshot.concepts ?? [])
    .map((concept) => {
      const tables = [...new Set((concept.bindings ?? []).map((b) => b.table))];
      const tableSet = new Set(tables);
      return {
        name: concept.name,
        label: concept.label,
        tables: tables.length,
        metrics: snapshot.metrics.filter((m) => m.status === 'valid' && tableSet.has(m.table))
          .length,
        relations: relations.filter((r) => r.subject === concept.name || r.object === concept.name)
          .length,
        sources: [...new Set(tables.map((t) => sourceOf.get(t)).filter((s): s is string => !!s))],
        documents: documents.filter((d) => (d.concepts ?? {})[concept.name]).map((d) => d.id),
        fromDocument: (concept.source ?? '').startsWith('document:'),
        problems: (concept.problems ?? []).length,
      };
    })
    .filter((c) => c.tables || c.documents.length)
    .sort((a, b) => b.tables + b.documents.length - (a.tables + a.documents.length));
}

export type DocumentsCard = {
  total: number;
  analyzed: number;
  processing: number;
  failed: number;
  /** Instances the documents name, and of those, of concepts the databases hold too. */
  instances: number;
  pages: number;
};

export function documentsCard(documents: DocumentRecord[]): DocumentsCard {
  const instances = documents.reduce(
    (n, d) => n + Object.values(d.concepts ?? {}).reduce((a, b) => a + b, 0),
    0,
  );
  return {
    total: documents.length,
    analyzed: documents.filter((d) => d.status === 'analyzed').length,
    processing: documents.filter((d) => d.status === 'processing' || d.status === 'uploaded')
      .length,
    failed: documents.filter((d) => d.status === 'failed').length,
    instances,
    pages: documents.reduce((n, d) => n + (d.segments ?? 0), 0),
  };
}

export type Attention = {
  pending: ChangeSet[];
  /** Concepts the checks doubted (a key of another shape, …). */
  doubted: { name: string; label: string; problems: string[] }[];
  /** Metrics a re-analysis would define differently, waiting for approval. */
  proposals: number;
  failedDocuments: number;
};

export function attention(
  snapshot: KnowledgeSnapshot | undefined,
  changes: ChangeSet[],
  documents: DocumentRecord[],
): Attention {
  return {
    pending: changes.filter((c) => c.status === 'pending'),
    doubted: (snapshot?.concepts ?? [])
      .filter((c) => (c.problems ?? []).length)
      .map((c) => ({ name: c.name, label: c.label, problems: c.problems })),
    proposals: (snapshot?.metrics ?? []).filter((m) => m.proposed).length,
    failedDocuments: documents.filter((d) => d.status === 'failed').length,
  };
}

export const attentionCount = (a: Attention) =>
  a.pending.length + a.doubted.length + a.proposals + a.failedDocuments;

export type GrowthPoint = {
  version: number;
  at: string;
  tables: number;
  joins: number;
  metrics: number;
  /** What made it: an analysis, an edit, a word learned in a conversation. */
  origin: 'analysis' | 'change' | 'conversation' | 'other';
};

export function growth(versions: KnowledgeVersion[]): GrowthPoint[] {
  return [...versions]
    .sort((a, b) => a.version - b.version)
    .map((v) => ({
      version: v.version,
      at: v.created_at,
      tables: v.tables,
      joins: v.joins,
      metrics: v.valid_metrics,
      origin: v.origin.startsWith('analysis')
        ? 'analysis'
        : v.origin.startsWith('change')
          ? 'change'
          : v.origin.startsWith('conversation')
            ? 'conversation'
            : 'other',
    }));
}
