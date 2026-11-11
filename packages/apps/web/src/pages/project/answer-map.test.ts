import { expect, test } from 'vitest';
import { initialKnowledge, type KnowledgeSnapshot } from '../../lib/knowledge';
import type { Answer } from '../../lib/questions';
import { answerMap, mapNeighborhood } from './answer-map';

function fixture() {
  const snapshot = {
    ...initialKnowledge('p'),
    version: 4,
    tables: [
      { id: 'db.payment', label: '결제', description: '결제 기록', columns: [] },
      {
        id: 'db.customer',
        label: '고객',
        columns: [{ name: 'store_id', label: '매장 ID', description: '고객의 등록 매장' }],
      },
    ],
    concepts: [
      {
        name: 'payment',
        label: '결제 개념',
        bindings: [{ table: 'db.payment', identity: true, aligned: true }],
      },
    ],
    concept_relations: [
      { id: 'r', table: 'db.payment', columns: ['customer_id'], join: 'j', label: '결제한 고객' },
    ],
    metrics: [{ id: 'payment_count', table: 'db.payment' }],
  } as unknown as KnowledgeSnapshot;
  const answer = {
    knowledge_version: 4,
    engine: 'queryspec',
    spec: {
      measures: [{ metric: 'payment_count', label: '결제 건수' }],
      dimensions: [{ table: 'db.customer', column: 'store_id', label: '매장 ID' }],
    },
    read: {
      knowledge_version: 4,
      tables: [
        { id: 'db.payment', label: '결제 기록' },
        { id: 'db.customer', label: '고객 기록' },
      ],
      joins: [{ child: 'db.payment.customer_id', parent: 'db.customer.id', join: 'j' }],
    },
  } as unknown as Answer;
  return { answer, snapshot };
}

test('maps only the saved join, with a separate attribute for the grouping criterion', () => {
  const { answer, snapshot } = fixture();
  const map = answerMap(answer, snapshot);
  expect(map.nodes.map((n) => n.label)).toEqual(['결제 개념', '고객 기록', '매장 ID']);
  expect(map.edges.map((edge) => [edge.from, edge.to, edge.kind])).toEqual([
    ['db.payment', 'db.customer', 'join'],
    ['db.customer', 'dimension:0', 'dimension'],
  ]);
  expect(map.edges[0].label).toBe('결제한 고객');
  expect(map.nodes[2].concept).toBe(false);
  expect(map.nodes[2].description).toBe('고객의 등록 매장');
});

test('never uses another version to supply concept names or relationship definitions', () => {
  const { answer, snapshot } = fixture();
  snapshot.version = 5;
  const map = answerMap(answer, snapshot);
  expect(map.snapshot).toBeUndefined();
  expect(map.nodes[0].label).toBe('결제 기록');
  expect(map.nodes[0].description).toBe('');
  expect(map.edges[0].label).toBe('');
  expect(map.edges[0].record).toBe('db.payment.customer_id = db.customer.id');
});

test('a fallback SQL answer does not display the failed spec as applied grouping', () => {
  const { answer, snapshot } = fixture();
  answer.engine = 'direct';
  const map = answerMap(answer, snapshot);
  expect(map.spec).toBeNull();
  expect(map.nodes).toHaveLength(2);
  expect(map.nodes.every((node) => !node.dimensions.length && !node.measures.length)).toBe(true);
});

test('missing read records and omitted joins cannot be reconstructed from the current ontology', () => {
  const { answer, snapshot } = fixture();
  expect(answerMap({ ...answer, read: null }, snapshot).nodes).toEqual([]);
  answer.read!.joins = [];
  expect(answerMap(answer, snapshot).edges.every((edge) => edge.kind === 'dimension')).toBe(true);
});

test('different roles of the same concept remain distinct recorded sources', () => {
  const { answer, snapshot } = fixture();
  snapshot.concepts![0].bindings.push({
    ...snapshot.concepts![0].bindings[0],
    table: 'db.customer',
  });
  const map = answerMap(answer, snapshot);
  expect(map.nodes[0].label).toBe(map.nodes[1].label);
  expect(map.edges[0].from).not.toBe(map.edges[0].to);
});

test('small maps keep their positions; a large map can focus any source without exceeding its limit', () => {
  const { answer, snapshot } = fixture();
  const map = answerMap(answer, snapshot);
  expect(mapNeighborhood(map.nodes, map.edges, 'db.customer')).toEqual(map.nodes);
  const many = Array.from({ length: 128 }, (_, index) => ({
    ...map.nodes[0],
    id: `table:${index}`,
  }));
  const shown = mapNeighborhood(many, [], 'table:127');
  expect(shown).toHaveLength(9);
  expect(shown[0].id).toBe('table:127');
});

test('an ad-hoc measure attaches through its explicit source without a registered metric', () => {
  const { answer, snapshot } = fixture();
  answer.spec!.measures = [
    {
      metric: null,
      table: 'db.payment',
      column: 'amount',
      aggregation: 'sum',
      label: '합계',
      divide_by: null,
    },
  ];
  const map = answerMap(answer, snapshot);
  expect(map.nodes.find((node) => node.table === 'db.payment')?.measures).toEqual(['합계']);
});

test('renaming every domain identifier preserves the structure without name-based heuristics', () => {
  const original = fixture();
  const renamed = JSON.parse(
    JSON.stringify(original)
      .replaceAll('db.payment', 'warehouse.record_x')
      .replaceAll('db.customer', 'warehouse.record_y')
      .replaceAll('customer_id', 'ref_73')
      .replaceAll('store_id', 'attribute_92')
      .replaceAll('payment_count', 'measurement_41'),
  );
  const before = answerMap(original.answer, original.snapshot);
  const after = answerMap(renamed.answer, renamed.snapshot);
  expect(
    after.nodes.map(({ concept, measures, dimensions }) => ({ concept, measures, dimensions })),
  ).toEqual(
    before.nodes.map(({ concept, measures, dimensions }) => ({ concept, measures, dimensions })),
  );
  expect(after.edges.map(({ kind, label }) => ({ kind, label }))).toEqual(
    before.edges.map(({ kind, label }) => ({ kind, label })),
  );
  expect(after.nodes[2].field).toBe('attribute_92');
});

test('a logical measure maps to recorded partitions only with explicit disjoint-family metadata', () => {
  const { answer, snapshot } = fixture();
  answer.spec!.measures = [
    { metric: null, table: 'logical.source', label: '합계', divide_by: null },
  ];
  answer.spec!.dimensions = [
    { table: 'logical.source', column: 'segment', label: '구분', time_grain: null },
  ];
  expect(answerMap(answer, snapshot).nodes.every((n) => n.measures.length === 0)).toBe(true);
  snapshot.partitioned_families = [
    {
      members: ['logical.source', 'db.payment'],
      key: 'id',
      shared: 0,
      held: {},
      run: 'confirmed',
      ranged_by: '',
    },
  ];
  const mapped = answerMap(answer, snapshot);
  expect(mapped.nodes.find((n) => n.id === 'db.payment')?.measures).toEqual(['합계']);
  expect(mapped.nodes.find((n) => n.field === 'segment')?.table).toBe('db.payment');
  snapshot.partitioned_families[0].shared = 3;
  expect(answerMap(answer, snapshot).nodes.every((n) => n.measures.length === 0)).toBe(true);
});
