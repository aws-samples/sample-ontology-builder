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

const binding = (
  table: string,
  columns: string[],
  identity = false,
  join: string | null = null,
) => ({
  table,
  columns,
  identity,
  join,
  coverage: join ? 0.99 : null,
  aligned: true,
});

const concept = (name: string, bindings: ReturnType<typeof binding>[]) => ({
  name,
  label: name,
  synonyms: [],
  identifiers: [],
  bindings,
  key_size: 1,
  problems: [],
});

test('approved concepts without table bindings remain visible in the project graph', () => {
  const graph = conceptGraph(
    {
      project_id: 'p',
      version: 1,
      created_at: '',
      tables: [],
      joins: [],
      code_domains: [],
      metrics: [],
      concepts: [concept('customer', []), concept('product', [])],
      relation_types: [
        {
          name: 'buys',
          label: 'Buys',
          description: '',
          domain: 'customer',
          range: 'product',
          source: 'document:d',
        },
      ],
    } as KnowledgeSnapshot,
    [],
  );
  expect(graph.concepts.map((item) => item.concept.name)).toEqual(['customer', 'product']);
  expect(graph.links).toHaveLength(1);
});

const relation = (
  subject: string,
  object: string,
  table: string,
  columns: string[],
  join: string | null,
) => ({
  id: `${subject}>${object}:${table}.${columns.join('+')}`,
  subject,
  object,
  table,
  columns,
  label: columns.join(' · '),
  join,
  coverage: join ? 0.99 : null,
});

const tables = [
  table('dw.sales', ['base_dt', 'txn_id', 'line_id']),
  table('dw.users', ['base_dt', 'guid']),
  table('dw.dims', ['dim_cd']),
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
    concept('payment_line', [binding('dw.sales', ['line_id'], true)]),
    concept('payment', [binding('dw.sales', ['txn_id'])]),
    concept('user', [
      binding('dw.users', ['guid'], true),
      binding('dw.sales', ['guid'], false, 'j1'),
    ]),
    concept('dimension', [binding('dw.dims', ['dim_cd'], true)]),
  ],
  concept_relations: [
    relation('payment_line', 'user', 'dw.sales', ['guid'], 'j1'),
    relation('payment_line', 'payment', 'dw.sales', ['txn_id'], null),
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

test('the graph draws the relations the knowledge holds, and marks a concept nothing connects', () => {
  const graph = conceptGraph(snapshot, tables);
  expect(graph.home.get('dw.sales')).toBe('payment_line');
  expect(graph.home.get('dw.users')).toBe('user');
  expect(graph.links.map((l) => `${l.from}>${l.to}:${l.measured}`).sort()).toEqual([
    'payment_line>payment:false',
    'payment_line>user:true',
  ]);
  const of = (name: string) => graph.concepts.find((c) => c.concept.name === name)!;
  expect(of('dimension').isolated).toBe(true);
  expect(of('user').isolated).toBe(false);
});

test('a count of distinct ids belongs to what it counts; other figures to what the table records', () => {
  const graph = conceptGraph(snapshot, tables);
  const of = (name: string) => graph.concepts.find((c) => c.concept.name === name)!;
  expect(of('payment_line').metrics.map((m) => m.id)).toEqual(['revenue']);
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

test('documents hang off the concepts they speak of; a concept they brought in shows without tables', () => {
  const withTeam = {
    ...snapshot,
    concepts: [
      ...snapshot.concepts,
      { ...concept('team', []), source: 'document:d1' },
      concept('forgotten', []),
    ],
    relation_types: [
      {
        name: 'serves',
        label: '담당한다',
        description: '',
        domain: 'team',
        range: 'user',
        source: '',
      },
    ],
  };
  const documents = [
    { id: 'd1', name: 'memo.md', summary: '', concepts: ['team', 'user', 'unknown'] },
  ];
  const graph = conceptGraph(withTeam, tables, documents);
  const names = graph.concepts.map((c) => c.concept.name);
  expect(names).toContain('team');
  expect(names).not.toContain('forgotten'); // no table, no document: nothing to show
  expect(graph.concepts.find((c) => c.concept.name === 'user')!.documents).toEqual(['d1']);
  // A kind of relation a document stated is a line between its concepts.
  expect(graph.links.find((l) => l.from === 'team' && l.to === 'user')!.stated[0].label).toBe(
    '담당한다',
  );

  const layout = layoutGraph(graph, tables, documents);
  const edges = layout.edges.filter((e) => e.kind === 'document').map((e) => e.target.ref);
  expect(edges.sort()).toEqual(['team', 'user']); // not a concept the knowledge lacks
});

test('a broader concept holding no table is drawn over the kinds of it the graph shows', () => {
  const kinds = {
    ...snapshot,
    concepts: [
      ...snapshot.concepts.map((c) =>
        c.name === 'payment_line' || c.name === 'payment' ? { ...c, broader: ['purchase'] } : c,
      ),
      concept('purchase', []),
      // Over nothing the graph shows: left out, as a concept of no table is.
      { ...concept('commerce', []), broader: [] },
      { ...concept('unseen', []), broader: ['commerce'] },
    ],
  } satisfies KnowledgeSnapshot;
  const graph = conceptGraph(kinds, tables);
  const names = graph.concepts.map((c) => c.concept.name);
  expect(names).toContain('purchase');
  expect(names).not.toContain('commerce');
  expect(graph.kinds).toEqual([
    { from: 'payment_line', to: 'purchase' },
    { from: 'payment', to: 'purchase' },
  ]);
  expect(graph.concepts.find((c) => c.concept.name === 'purchase')!.isolated).toBe(false);
  const edges = layoutGraph(graph, tables).edges.filter((e) => e.kind === 'broader');
  expect(edges.map((e) => `${e.source.ref}>${e.target.ref}`)).toEqual([
    'payment_line>purchase',
    'payment>purchase',
  ]);
});
