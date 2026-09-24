import i18n from '../../i18n';
import type { ConceptGraph, DocumentSource } from '../../lib/concept-graph';
import type {
  ChangeSet,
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
  /** Changes waiting to be applied to the active knowledge; none for an earlier version. */
  pending: ChangeSet[];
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

const LISTS: ListKind[] = [
  'concepts',
  'tables',
  'joins',
  'metrics',
  'codes',
  'terms',
  'proposals',
  'reviews',
];

/** Each list's title, in the screen's language at the time it is read. */
export const LIST_TITLE = Object.defineProperties(
  {},
  Object.fromEntries(
    LISTS.map((list) => [list, { enumerable: true, get: () => i18n.t(`concepts:lists.${list}`) }]),
  ),
) as Readonly<Record<ListKind, string>>;
