import type { JoinKnowledge, TableKnowledge } from './knowledge';
import { laneOf, layoutFocus, layoutMap } from './knowledge-map';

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

function columns(t: TableKnowledge, names: [string, TableKnowledge['columns'][number]['role']][]) {
  t.columns = names.map(([name, role]) => ({
    name,
    type: 'string',
    label: name,
    description: '',
    role,
    synonyms: [],
    unit: null,
    partition_key: false,
    code_domain: null,
    values: [],
    excludes_rows_when: null,
    excluded_rows: null,
  }));
  return t;
}

test('drilled in, pointing tables sit left, pointed-at tables right, joined column to column', () => {
  const users = columns(table('dw.users', 'snapshot'), [
    ['amount', 'measure'],
    ['guid', 'identifier'],
    ['country_cd', 'code'],
  ]);
  const sales = columns(table('dw.sales', 'event'), [['guid', 'identifier']]);
  const country = columns(table('meta.country', 'dimension'), [['cd', 'code']]);
  const codes = columns(table('meta.code', 'dictionary'), [['cd', 'code']]);
  const joins = [
    { ...join('dw.sales', 'dw.users'), pairs: [['guid', 'guid']] as [string, string][] },
    { ...join('dw.users', 'meta.country'), pairs: [['country_cd', 'cd']] as [string, string][] },
    {
      ...join('dw.users', 'meta.code'),
      pairs: [['country_cd', 'cd']] as [string, string][],
      parent_conditions: [['grp', 'G1']] as [string, string][],
    },
    join('dw.sales', 'meta.country'),
  ];
  const layout = layoutFocus(users, [users, sales, country, codes], joins);

  // Identifiers and codes read before measures.
  expect(layout.centre.rows.map((r) => r.column)).toEqual(['guid', 'country_cd', 'amount']);
  const card = (id: string) => layout.cards.find((c) => c.table.id === id)!;
  expect(card('dw.sales').side).toBe('left');
  expect(card('meta.country').side).toBe('right');
  expect(card('meta.code').rows[0].scope).toEqual([['grp', 'G1']]);
  // A join that does not touch the drilled table is not drawn.
  expect(layout.links.map((l) => `${l.focusColumn}->${l.other}`).sort()).toEqual([
    'country_cd->meta.code',
    'country_cd->meta.country',
    'guid->dw.sales',
  ]);
  // Cards on one side never overlap.
  const right = layout.cards.filter((c) => c.side === 'right');
  expect(right[1].y).toBeGreaterThanOrEqual(right[0].y + right[0].height);
});
