import {
  metricUses,
  proposalKey,
  proposalFingerprint,
  proposalTable,
  tableTitle,
  type KnowledgeSnapshot,
  type Proposal,
} from './knowledge';
import { sourceConflict, unchangedScope } from './no-value-review';

export const DECISIONS = [
  'identity',
  'calculation',
  'period',
  'filter',
  'definition',
  'missing',
  'wording',
] as const;
export type DecisionKind = (typeof DECISIONS)[number];

export type ReviewDecision = {
  id: string;
  proposal: Proposal;
  kinds: DecisionKind[];
  title: string;
  table: string;
  tableLabel: string;
  source: string;
  /** A grouping for navigation, never permission to apply all its changes. */
  group: string;
  affectedMetrics: string[];
  searchable: string;
};

function filtersOf(filters: { column: string; op: string; value: unknown }[]) {
  return filters
    .map((f) => JSON.stringify([f.column, f.op, f.value]))
    .sort()
    .join('\n');
}

/** A label change beside a new counting unit is still a counting-unit decision. */
export function decisionKinds(p: Proposal): DecisionKind[] {
  if (p.kind === 'definition_pair') return ['definition'];
  if (p.kind === 'no_value') return ['missing'];
  if (p.kind === 'exclusion' || p.kind === 'exclusion_scope') return ['filter'];
  const before = p.metric;
  const after = before.proposed;
  if (!after) return ['wording'];
  const kinds: DecisionKind[] = [];
  if ((before.target_column ?? null) !== (after.target_column ?? null)) kinds.push('identity');
  if (
    before.aggregation !== after.aggregation ||
    (before.divide_by ?? null) !== (after.divide_by ?? null)
  )
    kinds.push('calculation');
  if ((before.time_column ?? null) !== (after.time_column ?? null)) kinds.push('period');
  if (filtersOf(before.filters) !== filtersOf(after.filters)) kinds.push('filter');
  return kinds.length ? kinds : ['wording'];
}

export function decisionsOf(proposals: Proposal[], snapshot: KnowledgeSnapshot): ReviewDecision[] {
  const identityOrJoin = (decision: ReviewDecision) => {
    const p = decision.proposal;
    if (p.kind === 'metric' || p.kind === 'definition_pair') return false;
    return (
      p.column.role === 'identifier' ||
      (p.table.key_columns ?? []).includes(p.column.name) ||
      (snapshot.joins ?? []).some(
        (join) =>
          (join.child_table === p.table.id &&
            join.pairs.some(([child]) => child === p.column.name)) ||
          (join.parent_table === p.table.id &&
            join.pairs.some(([, parent]) => parent === p.column.name)),
      )
    );
  };
  /** Rows left out of a table are left out of every count made from it, not only of the
   * metrics that name the marking column. */
  const touches = (proposal: Exclude<Proposal, { kind: 'metric' | 'definition_pair' }>) => {
    const leavesOut = proposal.kind === 'exclusion' || proposal.kind === 'exclusion_scope';
    return snapshot.metrics.filter(
      (m) => m.table === proposal.table.id && (leavesOut || metricUses(m, proposal.column.name)),
    );
  };
  return proposals
    .map((proposal): ReviewDecision => {
      const table = proposalTable(proposal);
      const kinds = decisionKinds(proposal);
      const title =
        proposal.kind === 'metric'
          ? proposal.metric.label
          : proposal.kind === 'definition_pair'
            ? proposal.metrics[0].label
            : proposal.column.label || proposal.column.name;
      const direct =
        proposal.kind === 'metric'
          ? [proposal.metric.id]
          : proposal.kind === 'definition_pair'
            ? proposal.pair.metrics
            : touches(proposal).map((m) => m.id);
      const affected = new Set(direct);
      for (let grew = true; grew;) {
        grew = false;
        for (const metric of snapshot.metrics) {
          if (metric.divide_by && affected.has(metric.divide_by) && !affected.has(metric.id)) {
            affected.add(metric.id);
            grew = true;
          }
        }
      }
      const content =
        proposal.kind === 'metric'
          ? [
              proposal.metric.description,
              proposal.metric.proposed?.description,
              proposal.metric.target_column,
              proposal.metric.proposed?.target_column,
            ]
          : proposal.kind === 'definition_pair'
            ? proposal.metrics.map((m) => `${m.label} ${m.description}`)
            : [
                proposal.column.name,
                proposal.column.label,
                proposal.column.description,
                proposal.column.source_description,
                proposal.column.proposed_exclusion,
                proposal.column.proposed_no_value_marker,
              ];
      const tableLabel = proposal.table ? tableTitle(proposal.table) : table;
      return {
        id: proposalKey(proposal),
        proposal,
        kinds,
        title,
        table,
        tableLabel,
        source: proposal.table?.source_id ?? '',
        group: `${table}:${kinds[0]}`,
        affectedMetrics: [...affected],
        searchable: [title, tableLabel, table, ...content].filter(Boolean).join(' ').toLowerCase(),
      };
    })
    .sort(
      (a, b) =>
        Number(sourceConflict(b.proposal)) - Number(sourceConflict(a.proposal)) ||
        Number(unchangedScope(a.proposal)) - Number(unchangedScope(b.proposal)) ||
        DECISIONS.indexOf(a.kinds[0]) - DECISIONS.indexOf(b.kinds[0]) ||
        Number(identityOrJoin(b)) - Number(identityOrJoin(a)) ||
        b.affectedMetrics.length - a.affectedMetrics.length ||
        a.tableLabel.localeCompare(b.tableLabel) ||
        a.title.localeCompare(b.title),
    );
}

/** A deferred decision is tied to its content. Fresh evidence/content makes it visible. */
export function decisionFingerprint(decision: ReviewDecision): string {
  return proposalFingerprint(decision.proposal);
}
