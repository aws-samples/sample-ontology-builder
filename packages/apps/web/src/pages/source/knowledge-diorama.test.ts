import type { ColumnKnowledge, ConceptKnowledge, TableKnowledge } from '../../lib/knowledge';
import { diorama } from './knowledge-diorama';

const column = (name: string, role: ColumnKnowledge['role']): ColumnKnowledge => ({
  name,
  role,
  label: name,
  type: 'string',
  description: '',
  synonyms: [],
  unit: null,
  partition_key: false,
  code_domain: null,
  values: [],
  excludes_rows_when: null,
  excluded_rows: null,
});
const tables: TableKnowledge[] = [
  {
    id: 'db.users',
    name: 'users',
    label: 'Users',
    role: 'dimension',
    source_id: 's1',
    database: 'db',
    description: '',
    grain: '',
    temporal_partition_keys: [],
    latest_partition: {},
    key_verified: false,
    rows: 10,
    key_columns: [],
    columns: [
      column('id', 'identifier'),
      column('country', 'dimension'),
      column('other', 'attribute'),
    ],
  },
];
const concepts = [
  {
    name: 'user',
    label: 'User',
    bindings: [{ table: 'db.users', columns: ['id'], identity: false }],
  },
  {
    name: 'country',
    label: 'Country',
    bindings: [{ table: 'db.users', columns: ['country'], identity: false }],
  },
  {
    name: 'empty',
    label: 'Empty',
    bindings: [{ table: 'db.users', columns: [], identity: false }],
  },
] as ConceptKnowledge[];

test('isolating a layer hides other concepts and unassigned atoms without changing membership', () => {
  const shape = diorama(tables, [], [], concepts);
  const index = shape.layers.findIndex((layer) => layer.key === 'user');
  const before = shape.atoms.map((_, i) => shape.place('concepts', i));
  const isolated = shape.atoms.map((_, i) => shape.place('concepts', i, 'user'));
  expect(isolated.filter((p) => p.alpha > 0)).toHaveLength(1);
  isolated.forEach((place, i) => {
    expect(place.alpha).toBe(shape.layerOf[i] === index ? 1 : 0);
    expect([place.x, place.y, place.z]).toEqual([before[i].x, before[i].y, before[i].z]);
  });
  expect(shape.view('concepts', 'user').target.y).toBe(shape.layers[index].y);
  expect(shape.view('concepts', 'user').size).toBeLessThan(shape.view('concepts').size);
  expect(shape.atoms.map((_, i) => shape.place('concepts', i))).toEqual(before);
  expect(shape.atoms.every((_, i) => shape.place('concepts', i, 'empty').alpha === 0)).toBe(true);
});
