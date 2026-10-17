import type { Proposal } from './knowledge';
import type { ReviewDecision } from './review-decisions';

type NoValue = Extract<Proposal, { kind: 'no_value' }>;
export type NoValueDecision = ReviewDecision & { proposal: NoValue };
export type NoValueGroup = {
  key: string;
  items: NoValueDecision[];
  source: string;
};

/** The server resolves source claims and conflicts; the browser does not parse meaning. */
export function sourceConflict(proposal: Proposal): boolean {
  if (proposal.kind !== 'no_value') return false;
  return (
    proposal.column.value_resolutions?.find(
      (value) => value.value === proposal.column.proposed_no_value_marker,
    )?.source_conflict ?? false
  );
}

/** Only an approved convention groups columns. Similar source prose is not a scope. */
export function noValueGroups(decisions: ReviewDecision[]): NoValueGroup[] {
  const groups = new Map<string, NoValueGroup>();
  for (const decision of decisions) {
    if (decision.proposal.kind !== 'no_value') continue;
    const { table, column } = decision.proposal;
    const resolution = column.value_resolutions?.find(
      (value) => value.value === column.proposed_no_value_marker,
    );
    const key = resolution?.rule_id
      ? JSON.stringify([table.source_id, column.type, resolution.rule_id, resolution.value])
      : decision.id;
    const source =
      resolution?.claims?.map((claim) => claim.text).join(' · ') || column.source_description || '';
    const group = groups.get(key) ?? { key, source, items: [] };
    group.items.push(decision as NoValueDecision);
    groups.set(key, group);
  }
  return [...groups.values()];
}

/** Same fallback as core.knowledge.sql.rule_scope. It says current scope only, not
 * that future queries or other changes cannot be affected. */
export function unchangedScope(proposal: Proposal): boolean {
  if (proposal.kind !== 'exclusion_scope') return false;
  const { table, column } = proposal;
  const keys = [
    (table.key_columns ?? []).filter((key) => !(table.temporal_partition_keys ?? []).includes(key)),
    ...(table.unique_sets ?? []),
  ];
  const current =
    column.exclusion_scope ??
    (table.role === 'event' || keys.some((key) => key.includes(column.name)) ? 'row' : 'entity');
  return current === column.proposed_exclusion_scope;
}
