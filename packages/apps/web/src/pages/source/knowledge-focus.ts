import i18n from '../../i18n';
import type { ConceptGraph, DocumentSource } from '../../lib/concept-graph';
import type { ProjectGraphNode, ProjectGraphRead } from '../../lib/project-graph';
import type {
  ChangeSet,
  JoinKnowledge,
  KnowledgeSnapshot,
  MetricKnowledge,
  TableKnowledge,
} from '../../lib/knowledge';

/** What the knowledge view shows: one source's part of the snapshot, or all of it. */
export type KnowledgeScope = {
  projectId?: string;
  projectGraph?: ProjectGraphRead;
  projectList?: {
    nodes: ProjectGraphRead['nodes'];
    total: number;
    loading: boolean;
    error: unknown;
    more: boolean;
    loadMore: () => void;
  };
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
  | 'concepts'
  | 'tables'
  | 'joins'
  | 'metrics'
  | 'codes'
  | 'terms'
  | 'proposals'
  | 'reviews'
  | 'project';
export type TableTab = 'overview' | 'metrics' | 'joins' | 'columns' | 'documents';
export type ConceptTab = 'overview' | 'metrics' | 'tables';

/** What the inspector shows. `item` opens one metric (metrics tab) or column (columns tab). */
export type Focus =
  | { kind: 'concept'; id: string; tab?: ConceptTab }
  | { kind: 'table'; id: string; tab?: TableTab; item?: string }
  | { kind: 'join'; id: string }
  | { kind: 'document'; id: string }
  | { kind: 'list'; list: ListKind; words?: string };

/** Open typed graph results in the established inspector, including nested DB items. */
export function projectFocus(node: ProjectGraphNode, snapshot: KnowledgeSnapshot): Focus | null {
  if (
    (node.kind === 'code_set' || node.kind === 'code_value') &&
    node.applied &&
    typeof node.properties.table === 'string' &&
    typeof node.properties.column === 'string'
  )
    return {
      kind: 'table',
      id: node.properties.table,
      tab: 'columns',
      item: node.properties.column,
    };
  if (node.kind === 'document') return { kind: 'document', id: node.origin_id };
  if (node.kind === 'table') return { kind: 'table', id: node.origin_id };
  if (node.kind === 'column') {
    const table = snapshot.tables.find((t) =>
      t.columns.some((column) => `${t.id}.${column.name}` === node.origin_id),
    );
    const column = table?.columns.find((c) => `${table.id}.${c.name}` === node.origin_id);
    return table && column
      ? { kind: 'table', id: table.id, tab: 'columns', item: column.name }
      : null;
  }
  if (node.kind === 'metric') {
    const metric = snapshot.metrics.find((m) => m.id === node.origin_id);
    return metric ? { kind: 'table', id: metric.table, tab: 'metrics', item: metric.id } : null;
  }
  if (node.properties.role === 'term')
    return { kind: 'list', list: 'terms', words: node.origin_id };
  return { kind: 'concept', id: node.applied ? node.origin_id : node.id };
}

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
  'project',
];

/** Each list's title, in the screen's language at the time it is read. */
export const LIST_TITLE = Object.defineProperties(
  {},
  Object.fromEntries(
    LISTS.map((list) => [list, { enumerable: true, get: () => i18n.t(`concepts:lists.${list}`) }]),
  ),
) as Readonly<Record<ListKind, string>>;
