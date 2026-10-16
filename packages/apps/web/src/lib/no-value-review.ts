import type { Proposal } from './knowledge';
import type { ReviewDecision } from './review-decisions';

type NoValue = Extract<Proposal, { kind: 'no_value' }>;
export type NoValueDecision = ReviewDecision & { proposal: NoValue };
export type NoValueGroup = {
  key: string;
  items: NoValueDecision[];
  source: string;
};

/** Presentation counterpart of core.sources.value_definitions; the server still validates
 * every decision. An explicit code definition is not overridden by a symbol heuristic. */
export function sourceDefinesCode(description: string, value: string): boolean {
  /* eslint-disable no-restricted-syntax -- Source-data vocabulary in any UI language, not display copy. */
  const absence = new Set([
    '값없음',
    '값이없음',
    '결측',
    '결측값',
    '미수집',
    '해당없음',
    '미입력',
    'missing',
    'missingvalue',
    'novalue',
    'notcollected',
    'notapplicable',
    'null',
    '欠損',
    '欠損値',
    '値なし',
    '未収集',
    '該当なし',
    '未入力',
  ]);
  /* eslint-enable no-restricted-syntax */
  const bare = (text: string) =>
    text
      .trim()
      .replace(/^[`'"]+|[`'"]+$/g, '')
      .trim();
  return description.split(/[,;\n|]|\s+\/\s+/).some((clause) => {
    const at = clause.search(/[:=：]/);
    if (at < 0) return false;
    const left = bare(clause.slice(0, at));
    const right = bare(clause.slice(at + 1));
    const meaning = right === value ? left : left === value ? right : '';
    return Boolean(meaning) && !absence.has(meaning.replace(/\s+/g, '').toLowerCase());
  });
}

export function sourceConflict(proposal: Proposal): boolean {
  return (
    proposal.kind === 'no_value' &&
    sourceDefinesCode(
      proposal.column.source_description ?? '',
      proposal.column.proposed_no_value_marker ?? '',
    )
  );
}

/** Exact source, column identity/role and evidence, never the marker alone. No source
 * evidence means a separate decision; unselected members are explicit exceptions. */
export function noValueGroups(decisions: ReviewDecision[]): NoValueGroup[] {
  const groups = new Map<string, NoValueGroup>();
  for (const decision of decisions) {
    if (decision.proposal.kind !== 'no_value') continue;
    const { table, column } = decision.proposal;
    const source = column.source_description?.trim() ?? '';
    const key = source
      ? JSON.stringify([
          table.source_id,
          table.role,
          column.name,
          column.type,
          column.role,
          column.proposed_no_value_marker,
          source,
        ])
      : decision.id;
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
