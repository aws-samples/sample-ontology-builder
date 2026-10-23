import {
  shown,
  tableTitle,
  type KnowledgeSnapshot,
  type Reached,
  type Worded,
} from '../../lib/knowledge';
import { internalColumn } from '../../lib/identifier-reference';
import { locale } from '../../i18n';

export type ChangeLabel = { title: string; context: string };

/**
 * Names come from the version being viewed, or its own change records. Never substitute
 * today's knowledge for a historical version. Original IDs remain available in details.
 */
export function changeLabels(
  snapshot: KnowledgeSnapshot | undefined,
  reached: Reached[],
  language = locale(),
) {
  const shownLabel = (item: Worded, fallback = '') => shown(item, language).label || fallback;
  const concepts = new Map(
    reached.filter((r) => r.kind === 'concept').map((r) => [r.id, r.label || r.id]),
  );
  for (const concept of snapshot?.concepts ?? [])
    concepts.set(concept.name, shownLabel(concept, concept.name));
  const tables = new Map(snapshot?.tables.map((table) => [table.id, table]) ?? []);
  const metrics = new Map(snapshot?.metrics.map((metric) => [metric.id, metric]) ?? []);
  const terms = new Map(snapshot?.terms?.map((term) => [term.term, term]) ?? []);
  const relations = new Map(snapshot?.concept_relations?.map((r) => [r.id, r]) ?? []);
  const types = new Map(snapshot?.relation_types?.map((r) => [r.name, r]) ?? []);
  const joins = new Map(snapshot?.joins.map((join) => [join.id, join]) ?? []);
  const conceptName = (id: string) => concepts.get(id) || id;
  const tableName = (id: string) => {
    const table = tables.get(id);
    return table
      ? tableTitle({ ...table, label: shownLabel(table, table.name), i18n: {}, source_name: '' })
      : '';
  };
  const columns = (tableId: string, names: string[]) => {
    const table = tables.get(tableId);
    return names
      .map((name) => {
        const column = table?.columns.find((c) => c.name === name);
        return column ? shownLabel(column, name) : name;
      })
      .join(', ');
  };

  return (item: Reached): ChangeLabel => {
    const fallback = { title: item.label || item.id, context: '' };
    if (item.kind === 'metric') {
      const metric = metrics.get(item.id);
      if (metric)
        return { title: shownLabel(metric, metric.name), context: tableName(metric.table) };
    }
    if (item.kind === 'term') {
      const term = terms.get(item.id);
      if (term) return { title: shownLabel({ ...term, label: term.term }, term.term), context: '' };
    }
    if (item.kind === 'concept') return { title: conceptName(item.id), context: '' };
    if (item.kind === 'table' && tables.has(item.id))
      return { title: tableName(item.id), context: tables.get(item.id)?.source_name ?? '' };
    if (item.kind === 'column') {
      const ref = internalColumn(item.id);
      if (ref && tables.has(ref.table))
        return { title: columns(ref.table, [ref.column]), context: tableName(ref.table) };
    }
    if (item.kind === 'join') {
      const join = joins.get(item.id);
      if (join && tableName(join.child_table) && tableName(join.parent_table))
        return {
          title: `${tableName(join.child_table)} → ${tableName(join.parent_table)}`,
          context: join.pairs.map(([a, b]) => `${a} → ${b}`).join(', '),
        };
    }
    if (item.kind === 'relation_type') {
      const relation = types.get(item.id);
      if (relation)
        return {
          title: `${conceptName(relation.domain)} → ${conceptName(relation.range)}`,
          context: shownLabel(relation, relation.name),
        };
    }
    if (item.kind === 'relation') {
      const relation = relations.get(item.id);
      // Removed relations can be absent from the snapshot. Recognize only the documented
      // internal-table form; preserve an unknown ID instead of guessing its structure.
      const parsed = /^([^>]+)>([^>]+):(table_[0-9a-f]{32}\..+)$/.exec(item.id);
      const ref = parsed ? internalColumn(parsed[3]) : undefined;
      const subject = relation?.subject ?? parsed?.[1];
      const object = relation?.object ?? parsed?.[2];
      if (subject && object) {
        const tableId = relation?.table ?? ref?.table ?? '';
        const names = relation?.columns ?? (ref ? [ref.column] : []);
        return {
          title: `${conceptName(subject)} → ${conceptName(object)}`,
          context: [tableName(tableId), columns(tableId, names)].filter(Boolean).join(' · '),
        };
      }
    }
    return fallback;
  };
}
