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
};

export type ListKind = 'tables' | 'joins' | 'metrics' | 'codes' | 'terms' | 'proposals';
export type TableTab = 'overview' | 'metrics' | 'joins' | 'columns';

/** What the inspector shows. `item` opens one metric (metrics tab) or column (columns tab). */
export type Focus =
  | { kind: 'table'; id: string; tab?: TableTab; item?: string }
  | { kind: 'join'; id: string }
  | { kind: 'list'; list: ListKind };

/** One step of the view: what is inspected, and which table the map is drilled into. */
export type View = { focus: Focus | null; drill: string | null };

export const LIST_TITLE: Record<ListKind, string> = {
  tables: '테이블',
  joins: '확인된 조인',
  metrics: '지표',
  codes: '코드 목록',
  terms: '배운 용어',
  proposals: '검토할 변경 제안',
};
