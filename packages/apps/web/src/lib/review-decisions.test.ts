import { expect, test } from 'vitest';
import type { KnowledgeSnapshot, Proposal } from './knowledge';
import { decisionKinds, decisionsOf } from './review-decisions';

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

test('rows left out of a table touch every count made from it, a marker only what reads its column', () => {
  const orders = { id: 'shop.orders', name: 'orders', label: 'Orders', key_columns: ['order_id'] };
  const metricOf = (id: string, more: object = {}) => ({
    id,
    label: id,
    table: orders.id,
    target_column: 'amount',
    time_column: 'paid_on',
    filters: [],
    divide_by: null,
    ...more,
  });
  const snapshot = {
    tables: [orders],
    joins: [],
    metrics: [
      metricOf('revenue'),
      metricOf('order_count', { target_column: null }),
      metricOf('coupon_orders', { filters: [{ column: 'coupon', op: '=', value: 'Y' }] }),
      metricOf('visits', { table: 'shop.visits' }),
      // Counted elsewhere, over a count made from this table.
      metricOf('visits_per_order', { table: 'shop.visits', divide_by: 'order_count' }),
    ],
  } as unknown as KnowledgeSnapshot;
  const asked = (kind: string, column: string) =>
    decisionsOf(
      [{ kind, table: orders, column: { name: column, role: 'code' } } as unknown as Proposal],
      snapshot,
    )[0].affectedMetrics.sort();
  expect(asked('exclusion', 'channel')).toEqual([
    'coupon_orders',
    'order_count',
    'revenue',
    'visits_per_order',
  ]);
  expect(asked('no_value', 'coupon')).toEqual(['coupon_orders']);
  expect(asked('no_value', 'channel')).toEqual([]);
});
