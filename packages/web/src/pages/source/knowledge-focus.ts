import type { ConceptGraph, DocumentSource } from '../../lib/concept-graph';
import type {
  JoinKnowledge,
  KnowledgeSnapshot,
  MetricKnowledge,
  TableKnowledge,
} from '../../lib/knowledge';

/** What the knowledge view shows: one source's part of the snapshot, or all of it. */
export type KnowledgeScope = {
  snapshot: KnowledgeSnapshot;
  tables: TableKnowledge[];
  joins: JoinKnowledge[];
  metrics: MetricKnowledge[];
  concepts: ConceptGraph;
  /** Analysed documents, by the concepts they speak of (the knowledge graph only). */
  documents: DocumentSource[];
};

export type ListKind =
  'concepts' | 'tables' | 'joins' | 'metrics' | 'codes' | 'terms' | 'proposals' | 'reviews';
export type TableTab = 'overview' | 'metrics' | 'joins' | 'columns';
export type ConceptTab = 'overview' | 'metrics' | 'tables';

/** What the inspector shows. `item` opens one metric (metrics tab) or column (columns tab). */
export type Focus =
  | { kind: 'concept'; id: string; tab?: ConceptTab }
  | { kind: 'table'; id: string; tab?: TableTab; item?: string }
  | { kind: 'join'; id: string }
  | { kind: 'document'; id: string }
  | { kind: 'list'; list: ListKind; words?: string };

/** What the map is drilled into: a table's columns, or where a concept lives. */
export type Drill = { kind: 'table' | 'concept'; id: string };

/** One step of the view: what is inspected, and what the map is drilled into. */
export type View = { focus: Focus | null; drill: Drill | null };

export const LIST_TITLE: Record<ListKind, string> = {
  concepts: '개념',
  tables: '테이블',
  joins: '확인된 조인',
  metrics: '지표',
  codes: '코드 목록',
  terms: '배운 용어',
  proposals: '검토할 변경 제안',
  reviews: '확인할 개념',
};
