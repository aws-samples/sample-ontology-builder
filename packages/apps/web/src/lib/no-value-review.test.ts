import { expect, test } from 'vitest';
import type { KnowledgeSnapshot, Proposal } from './knowledge';
import { proposalFingerprint } from './knowledge';
import { noValueGroups, sourceConflict, unchangedScope } from './no-value-review';
import { decisionsOf } from './review-decisions';

const proposal = (table: string, source_description = 'Missing: _', source = 's'): Proposal =>
  ({
    kind: 'no_value',
    table: { id: table, source_id: source, label: table, name: table, role: 'snapshot' },
    column: {
      name: 'status',
      type: 'string',
      role: 'code',
      label: 'Status',
      description: '',
      source_description,
      proposed_no_value_marker: '_',
      proposed_no_value_share: 0.2,
    },
  }) as Proposal;
const snapshot = { metrics: [] } as unknown as KnowledgeSnapshot;

test('only an approved rule groups columns, never matching source prose alone', () => {
  const a = proposal('a');
  const b = proposal('b');
  const c = proposal('c', 'Normal: _');
  if (a.kind !== 'no_value' || b.kind !== 'no_value' || c.kind !== 'no_value')
    throw new Error('fixture');
  const resolution = {
    value: '_',
    meaning: 'missing' as const,
    state: 'confirmed' as const,
    rule_id: 'approved',
    basis: 'basis',
    source_conflict: false,
    claims: [],
    join_policy: 'raw_equality' as const,
    row_policy: 'preserve' as const,
  };
  a.column.value_resolutions = [resolution];
  b.column.value_resolutions = [resolution];
  c.column.value_resolutions = [
    { ...resolution, rule_id: '', state: 'conflict', source_conflict: true },
  ];
  const decisions = decisionsOf([a, b, c, proposal('d'), proposal('e')], snapshot);
  expect(noValueGroups(decisions)).toHaveLength(4);
  expect(
    noValueGroups(decisions)
      .find((g) => g.items.length === 2)
      ?.items.map((d) => d.table),
  ).toEqual(['a', 'b']);
  expect(decisions[0].table).toBe('c');
});

test('the browser displays server conflict state without interpreting descriptions', () => {
  const p = proposal('a', 'Normal: _');
  expect(sourceConflict(p)).toBe(false);
  if (p.kind !== 'no_value') throw new Error('fixture');
  p.column.value_resolutions = [
    {
      value: '_',
      meaning: 'unknown',
      state: 'unresolved',
      basis: '',
      rule_id: '',
      source_conflict: true,
      claims: [],
      join_policy: 'raw_equality',
      row_policy: 'preserve',
    },
  ];
  expect(sourceConflict(p)).toBe(true);
  expect(proposalFingerprint(p)).not.toBe(proposalFingerprint(proposal('a', 'Changed source')));
});

test('scope confirmation is separated from a scope change, including keys', () => {
  const scope = (role: string, keys: string[] = [], unique: string[][] = []): Proposal =>
    ({
      kind: 'exclusion_scope',
      table: { role, key_columns: keys, unique_sets: unique, temporal_partition_keys: ['day'] },
      column: { name: 'flag', proposed_exclusion_scope: 'entity' },
    }) as unknown as Proposal;
  expect(unchangedScope(scope('snapshot'))).toBe(true);
  expect(unchangedScope(scope('event'))).toBe(false);
  expect(unchangedScope(scope('snapshot', ['day', 'flag']))).toBe(false);
  expect(unchangedScope(scope('snapshot', [], [['flag']]))).toBe(false);
});
