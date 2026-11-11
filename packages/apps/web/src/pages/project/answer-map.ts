import { parseIdentifier } from '../../lib/concept-graph';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { Answer } from '../../lib/questions';

export type AnswerMapNode = {
  id: string;
  table: string;
  field?: string;
  dimensionIndex?: number;
  label: string;
  sourceLabel: string;
  concept: boolean;
  description: string;
  measures: string[];
  dimensions: string[];
};
export type AnswerMapEdge = {
  id: string;
  from: string;
  to: string;
  label: string;
  columns: string;
  record: string;
  kind: 'join' | 'dimension';
};

/** Only the saved read establishes an edge. A matching snapshot can name it. */
export function answerMap(answer: Answer, supplied?: KnowledgeSnapshot) {
  const read = answer.read;
  const snapshot =
    supplied?.version === answer.knowledge_version &&
    (!read || read.knowledge_version === supplied.version)
      ? supplied
      : undefined;
  // A failed spec can remain attached to an answer produced by another engine.
  const spec = !answer.engine || answer.engine === 'queryspec' ? answer.spec : null;
  // Physical partitions are connected only by the saved, confirmed family metadata.
  const sameSource = (logical: string | null | undefined, physical: string) =>
    Boolean(
      logical &&
      (logical === physical ||
        snapshot?.partitioned_families?.some(
          (family) =>
            family.shared === 0 &&
            family.members.includes(logical) &&
            family.members.includes(physical),
        )),
    );
  const nodes: AnswerMapNode[] = (read?.tables ?? []).map((table) => {
    const concepts = snapshot?.concepts?.filter((concept) =>
      concept.bindings.some((b) => b.table === table.id && b.identity && b.aligned),
    );
    const concept = concepts?.length === 1 ? concepts[0] : undefined;
    const definition = snapshot?.tables.find((t) => t.id === table.id);
    return {
      id: table.id,
      table: table.id,
      label: concept?.label || table.label || table.id,
      sourceLabel: table.label || definition?.label || table.id,
      concept: Boolean(concept),
      description: concept?.description || definition?.description || '',
      measures: (spec?.measures ?? [])
        .filter((m) =>
          sameSource(
            m.metric ? snapshot?.metrics.find((metric) => metric.id === m.metric)?.table : m.table,
            table.id,
          ),
        )
        .map((m) => m.label),
      dimensions: (spec?.dimensions ?? [])
        .filter((d) => sameSource(d.table, table.id))
        .map((d) => d.label),
    };
  });
  const ids = new Set(nodes.map((node) => node.id));
  const edges: AnswerMapEdge[] = [];
  for (const [index, join] of (read?.joins ?? []).entries()) {
    const child = parseIdentifier(join.child);
    const parent = parseIdentifier(join.parent);
    if (!ids.has(child.table) || !ids.has(parent.table)) continue;
    const relations = snapshot?.concept_relations?.filter(
      (r) =>
        join.join &&
        r.join === join.join &&
        r.table === child.table &&
        r.columns.includes(child.column),
    );
    const label = relations?.length === 1 ? relations[0].label : '';
    const columnLabel = (table: string, column: string) =>
      snapshot?.tables.find((t) => t.id === table)?.columns.find((c) => c.name === column)?.label ||
      column;
    edges.push({
      id: `join:${index}`,
      from: child.table,
      to: parent.table,
      label,
      columns: `${columnLabel(child.table, child.column)} → ${columnLabel(parent.table, parent.column)}`,
      record: `${join.child} = ${join.parent}`,
      kind: 'join',
    });
  }
  for (const [index, dimension] of (spec?.dimensions ?? []).entries()) {
    // An attribute used to group results is not a claim that its target entity was read.
    if (!dimension.column) continue;
    const targets = [...ids].filter((table) => sameSource(dimension.table, table));
    for (const table of targets) {
      const suffix = targets.length === 1 ? `${index}` : `${index}:${table}`;
      const id = `dimension:${suffix}`;
      const column = snapshot?.tables
        .find((t) => t.id === table)
        ?.columns.find((c) => c.name === dimension.column);
      nodes.push({
        id,
        table,
        field: dimension.column,
        dimensionIndex: index,
        label: dimension.label,
        sourceLabel: nodes.find((node) => node.id === table)?.sourceLabel || table,
        concept: false,
        description: column?.description || '',
        measures: [],
        dimensions: [dimension.label],
      });
      edges.push({
        id: `group:${suffix}`,
        from: table,
        to: id,
        label: '',
        columns: dimension.label,
        record: `${table}.${dimension.column}`,
        kind: 'dimension',
      });
    }
  }
  return { nodes, edges, snapshot, spec };
}

/** A bounded neighborhood; every saved table remains selectable in the navigator. */
export function mapNeighborhood(
  nodes: AnswerMapNode[],
  edges: AnswerMapEdge[],
  focus: string | undefined,
  limit = 9,
) {
  // Small maps keep a stable component order, regardless of the current selection.
  if (nodes.length <= limit) focus = undefined;
  const first =
    nodes.find((n) => n.id === focus) ?? nodes.find((n) => n.measures.length) ?? nodes[0];
  if (!first) return [];
  const visited = new Set([first.id]);
  const queue = [first];
  for (let at = 0; at < nodes.length && queue.length < limit; at++) {
    if (!queue[at]) {
      const next = nodes.find((node) => !visited.has(node.id));
      if (!next) break;
      queue.push(next);
      visited.add(next.id);
    }
    for (const edge of edges) {
      const id = edge.from === queue[at].id ? edge.to : edge.to === queue[at].id ? edge.from : null;
      const next = nodes.find((node) => node.id === id);
      if (next && !visited.has(next.id) && queue.length < limit) {
        queue.push(next);
        visited.add(next.id);
      }
    }
  }
  for (const node of nodes) {
    if (queue.length >= limit) break;
    if (!visited.has(node.id)) {
      queue.push(node);
      visited.add(node.id);
    }
  }
  return queue;
}
