import { conceptGraph, layoutGraph } from './concept-graph';
import type { KnowledgeSnapshot, MetricKnowledge, TableKnowledge } from './knowledge';

function table(id: string, keys: string[]): TableKnowledge {
  const [database, name] = id.split('.');
  return {
    id,
    source_id: 's',
    database,
    name,
    label: name,
    description: '',
    role: 'event',
    grain: '',
    temporal_partition_keys: [],
    latest_partition: {},
    rows: null,
    columns: [],
    key_columns: keys,
    key_verified: true,
  };
}

function metric(id: string, tableId: string, over: Partial<MetricKnowledge>): MetricKnowledge {
  return {
    id,
    name: id,
    label: id,
    description: '',
    synonyms: [],
    table: tableId,
    aggregation: 'sum',
    target_column: 'amount',
    filters: [],
    time_column: null,
    unknowns: [],
    status: 'valid',
    problems: [],
    proposed: null,
    ...over,
  };
}

const concept = (name: string, identifiers: string[]) => ({
  name,
  label: name,
  synonyms: [],
  identifiers,
});

const tables = [
  table('dw.sales', ['base_dt', 'txn_id', 'line_id']),
  table('dw.users', ['base_dt', 'guid']),
];
const snapshot = {
  project_id: 'p',
  version: 1,
  created_at: '',
  tables,
  joins: [],
  code_domains: [],
  metrics: [
    metric('revenue', 'dw.sales', {}),
    metric('buyers', 'dw.sales', { aggregation: 'count_distinct', target_column: 'guid' }),
  ],
  concepts: [
    concept('payment', ['dw.sales.txn_id']),
    concept('payment_line', ['dw.sales.line_id']),
    concept('user', ['dw.sales.guid', 'dw.users.guid']),
  ],
  terms: [
    {
      term: '결제자',
      meaning: '',
      refers: [{ table: 'dw.sales', column: 'guid' }],
      synonyms: [],
      source: '',
      added_by: '',
      added_at: '',
    },
  ],
} satisfies KnowledgeSnapshot;

test('a table records the concept its key names, and points at the others it holds', () => {
  const graph = conceptGraph(snapshot, tables);
  // Its key names both payment and payment line; it records the more widely held one.
  expect(graph.home.get('dw.sales')).toBe('payment');
  expect(graph.home.get('dw.users')).toBe('user');
  expect(graph.links.map((l) => `${l.from}>${l.to}`).sort()).toEqual([
    'payment>user',
    'payment_line>payment',
  ]);
});

test('a count of distinct ids belongs to what it counts; other figures to what the table records', () => {
  const graph = conceptGraph(snapshot, tables);
  const of = (name: string) => graph.concepts.find((c) => c.concept.name === name)!;
  expect(of('payment').metrics.map((m) => m.id)).toEqual(['revenue']);
  expect(of('user').metrics.map((m) => m.id)).toEqual(['buyers']);
  expect(of('user').terms.map((t) => t.term)).toEqual(['결제자']);
});

test('the same knowledge always draws the same picture', () => {
  const graph = conceptGraph(snapshot, tables);
  const first = layoutGraph(graph, tables).nodes.map((n) => [n.id, n.x, n.y]);
  expect(
    layoutGraph(conceptGraph(snapshot, [...tables].reverse()), tables).nodes.map((n) => [
      n.id,
      n.x,
      n.y,
    ]),
  ).toEqual(first);
});
