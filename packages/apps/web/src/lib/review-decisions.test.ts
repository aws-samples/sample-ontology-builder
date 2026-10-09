import { expect, test } from 'vitest';
import type { Proposal } from './knowledge';
import { decisionKinds } from './review-decisions';

const metric = (after: object): Proposal =>
  ({
    kind: 'metric',
    table: undefined,
    metric: {
      aggregation: 'count_distinct',
      target_column: 'account_id',
      filters: [],
      time_column: 'day',
      divide_by: null,
      proposed: {
        aggregation: 'count_distinct',
        target_column: 'account_id',
        filters: [],
        time_column: 'day',
        divide_by: null,
        ...after,
      },
    },
  }) as unknown as Proposal;

test('a new counting identity is not classified as wording because its label changed too', () => {
  expect(decisionKinds(metric({ target_column: 'character_id', label: 'Players' }))).toEqual([
    'identity',
  ]);
  expect(decisionKinds(metric({ aggregation: 'count', target_column: null }))).toEqual([
    'identity',
    'calculation',
  ]);
});

test('filter order and a renamed metric do not change its computation classification', () => {
  expect(decisionKinds(metric({ label: 'Account count' }))).toEqual(['wording']);
  expect(decisionKinds(metric({ time_column: 'registered_at' }))).toEqual(['period']);
  expect(decisionKinds(metric({ filters: [{ column: 'test', op: '=', value: 'N' }] }))).toEqual([
    'filter',
  ]);
});
