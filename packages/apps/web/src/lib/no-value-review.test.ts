import { expect, test } from 'vitest';
import type { KnowledgeSnapshot, Proposal } from './knowledge';
import { proposalFingerprint } from './knowledge';
import { noValueGroups, sourceDefinesCode, unchangedScope } from './no-value-review';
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

test('same marker does not group different meanings, sources or absent evidence', () => {
  const decisions = decisionsOf(
    [
      proposal('a'),
      proposal('b'),
      proposal('c', 'Normal: _'),
      proposal('d', 'Missing: _', 'other-source'),
      proposal('e', ''),
      proposal('f', ''),
    ],
    snapshot,
  );
  const groups = noValueGroups(decisions);
  expect(groups).toHaveLength(5);
  expect(groups.find((g) => g.items.length === 2)?.items.map((d) => d.table)).toEqual(['a', 'b']);
  expect(decisions[0].table).toBe('c'); // conflict is first
});

test('explicit assignments override shape, but prose and code substrings do not', () => {
  for (const text of [
    '유형 (정상:_ / 로그 미발생:NO_LOG)',
    '`_` = Normal',
    '正常：_',
    '유형 (로그없음:NO_LOG / 정상:_)',
    '유형 ((로그없음:NO_LOG / 정상:_))',
    "User's status (normal: _ / missing: '-')",
    "Users' status (normal: _ / missing: '-')",
    "Owner's user's status (normal: _ / missing: '-')",
    "Cafe\u0301's status (normal: _ / missing: '-')",
  ]) {
    expect(sourceDefinesCode(text, '_')).toBe(true);
  }
  for (const text of [
    'Missing: _',
    '_ = 해당 없음',
    'Normal: A_B',
    'some_code contains _',
    '유형 (값 없음:_ / A:정상)',
    '유형 (A:정상 / 값 없음:_)',
  ]) {
    expect(sourceDefinesCode(text, '_')).toBe(false);
  }
  expect(sourceDefinesCode('Codes (normal: "(none)" / missing: "-")', '(none)')).toBe(true);
  expect(sourceDefinesCode('Codes ("a=b": normal / "-": missing)', 'a=b')).toBe(true);
  expect(sourceDefinesCode('Codes (normal: "a,b" / "-": missing)', 'a,b')).toBe(true);
  for (const quote of ["'", '"']) {
    for (const value of ['(none)', 'a=b', 'a,b', 'a / b', "can't (active)", "user's a,b"]) {
      expect(
        sourceDefinesCode(`Type (normal: ${quote}${value}${quote} / missing: '-')`, value),
      ).toBe(true);
    }
  }
  expect(sourceDefinesCode("User's status (missing: _ / normal: 'A')", '_')).toBe(false);
  expect(proposalFingerprint(proposal('a'))).not.toBe(
    proposalFingerprint(proposal('a', 'Normal: _')),
  );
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
