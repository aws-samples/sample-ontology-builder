import type { JoinKnowledge, TableKnowledge } from './knowledge';
import { laneOf, layoutMap } from './knowledge-map';

function table(id: string, role: TableKnowledge['role']): TableKnowledge {
  const [database, name] = id.split('.');
  return {
    id,
    source_id: 's',
    database,
    name,
    label: name,
    description: '',
    role,
    grain: '',
    temporal_partition_keys: [],
    latest_partition: {},
    rows: null,
    columns: [],
    key_columns: [],
    key_verified: false,
  };
}

function join(child: string, parent: string): JoinKnowledge {
  return {
    id: `${child}->${parent}`,
    child_table: child,
    parent_table: parent,
    pairs: [['a', 'b']],
    parent_conditions: [],
    cardinality: 'N:1',
    inner_safe: true,
    coverage: 1,
  };
}

test('tables fall into lanes by role and the picture is the same every time', () => {
  const tables = [
    table('dw.sales', 'event'),
    table('dw.users', 'snapshot'),
    table('meta.country', 'dimension'),
    table('meta.code', 'dictionary'),
  ];
  expect(tables.map(laneOf)).toEqual(['event', 'snapshot', 'reference', 'reference']);
  const joins = [join('dw.sales', 'meta.country'), join('dw.users', 'meta.code')];
  const first = layoutMap(tables, joins);
  expect(layoutMap([...tables].reverse(), joins)).toEqual(first);
  const x = (id: string) => first.nodes.find((n) => n.table.id === id)!.x;
  expect(x('dw.sales')).toBeLessThan(x('dw.users'));
  expect(x('dw.users')).toBeLessThan(x('meta.country'));
});

test('a reference table sits beside the tables that use it', () => {
  const tables = [
    table('dw.a', 'event'),
    table('dw.b', 'event'),
    table('meta.for_b', 'dimension'),
    table('meta.for_a', 'dimension'),
  ];
  const layout = layoutMap(tables, [join('dw.a', 'meta.for_a'), join('dw.b', 'meta.for_b')]);
  const y = (id: string) => layout.nodes.find((n) => n.table.id === id)!.y;
  expect(y('meta.for_a')).toBeLessThan(y('meta.for_b'));
});
