import {
  metricUses,
  proposalKey,
  proposalTable,
  tableTitle,
  type KnowledgeSnapshot,
  type Proposal,
} from './knowledge';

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
      const affectedMetrics =
        proposal.kind === 'metric'
          ? [proposal.metric.id]
          : proposal.kind === 'definition_pair'
            ? proposal.pair.metrics
            : snapshot.metrics
                .filter((m) => m.table === table && metricUses(m, proposal.column.name))
                .map((m) => m.id);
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
        affectedMetrics,
        searchable: [title, tableLabel, table, JSON.stringify(proposal)].join(' ').toLowerCase(),
      };
    })
    .sort(
      (a, b) =>
        DECISIONS.indexOf(a.kinds[0]) - DECISIONS.indexOf(b.kinds[0]) ||
        a.tableLabel.localeCompare(b.tableLabel) ||
        a.title.localeCompare(b.title),
    );
}

/** A deferred decision is tied to its content. Fresh evidence/content makes it visible. */
export function decisionFingerprint(decision: ReviewDecision): string {
  const p = decision.proposal;
  return JSON.stringify([
    decision.id,
    p.kind === 'metric' ? p.metric.proposed : p.kind === 'definition_pair' ? p.pair : p.column,
  ]);
}
