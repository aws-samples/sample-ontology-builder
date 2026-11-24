import type { ConceptKnowledge, TableKnowledge, TermKnowledge } from '../../lib/knowledge';
import {
  blankFilter,
  blankMetric,
  columnChanges,
  conceptAdd,
  conceptBind,
  conceptChanges,
  definitionAdd,
  exclusionChoices,
  filterValue,
  kindOfChange,
  metricAdd,
  metricOfForm,
  metricUpdate,
  newConceptCheck,
  tableUpdate,
  termUpdate,
  toggleColumn,
  words,
} from './knowledge-edits';

const table = {
  id: 'dw.orders',
  name: 'orders',
  label: 'Orders',
  description: 'one row per order',
  columns: [
    {
      name: 'status',
      label: 'Status',
      description: '',
      synonyms: ['state'],
      values: ['A', 'B'],
      excludes_rows_when: null,
      role: 'dimension',
    },
    {
      name: 'ordered_at',
      label: '',
      description: '',
      synonyms: [],
      values: [],
      excludes_rows_when: 'X',
      role: 'time',
    },
  ],
} as unknown as TableKnowledge;

const concept = {
  name: 'customer',
  label: 'Customer',
  synonyms: ['buyer'],
  key_size: 1,
} as unknown as ConceptKnowledge;

test('words are the commas between them, trimmed, none empty', () => {
  expect(words(' a, b ,, c ,')).toEqual(['a', 'b', 'c']);
  expect(words('')).toEqual([]);
});

test('a table edit carries only what was changed', () => {
  expect(tableUpdate(table, { label: 'Orders', description: 'one row per order' })).toEqual({
    kind: 'table.update',
    table: 'dw.orders',
  });
  expect(tableUpdate(table, { label: 'All orders', description: 'one row per order' })).toEqual({
    kind: 'table.update',
    table: 'dw.orders',
    label: 'All orders',
  });
});

test('a column edit is its words, then its exclusion, each only when changed', () => {
  const same = { label: 'Status', description: '', synonyms: 'state', exclusion: '' };
  expect(columnChanges(table, 'status', same)).toEqual([]);
  expect(
    columnChanges(table, 'status', { ...same, synonyms: 'state, phase', exclusion: 'B' }),
  ).toEqual([
    { kind: 'column.update', table: 'dw.orders', column: 'status', synonyms: ['state', 'phase'] },
    { kind: 'exclusion.set', table: 'dw.orders', column: 'status', value: 'B' },
  ]);
  // An exclusion taken away is cleared, as null.
  expect(
    columnChanges(table, 'ordered_at', { label: '', description: '', synonyms: '', exclusion: '' }),
  ).toEqual([{ kind: 'exclusion.set', table: 'dw.orders', column: 'ordered_at', value: null }]);
});

test('an exclusion set by hand and not seen by the analysis is still a choice, first', () => {
  expect(exclusionChoices('', ['A', 'B'])).toEqual(['A', 'B']);
  expect(exclusionChoices('A', ['A', 'B'])).toEqual(['A', 'B']);
  expect(exclusionChoices('Z', ['A', 'B'])).toEqual(['Z', 'A', 'B']);
});

test('a metric form with no target counts rows; a list operator takes words', () => {
  expect(
    metricOfForm({
      label: 'Orders',
      description: '',
      synonyms: 'count, n',
      aggregation: 'count',
      target: '',
      filters: [],
      time: 'ordered_at',
    }),
  ).toEqual({
    label: 'Orders',
    description: '',
    synonyms: ['count', 'n'],
    aggregation: 'count',
    target_column: null,
    filters: [],
    time_column: 'ordered_at',
  });
  expect(filterValue('in', 'A, B')).toEqual(['A', 'B']);
  expect(filterValue('not in', 'A')).toEqual(['A']);
  expect(filterValue('=', 'A, B')).toBe('A, B');
  expect(blankFilter(table)).toEqual({ column: 'status', op: '=', value: '' });
});

test('a metric edited says a target or time column taken away is cleared', () => {
  const edited = { ...blankMetric(table), label: 'Orders', time_column: null };
  expect(metricUpdate('m1', edited)).toEqual({
    kind: 'metric.update',
    metric: 'm1',
    label: 'Orders',
    description: '',
    synonyms: [],
    aggregation: 'count',
    filters: [],
    clear_target: true,
    clear_time: true,
  });
  expect(
    metricUpdate('m1', { ...edited, target_column: 'status', time_column: 'ordered_at' }),
  ).toMatchObject({ target_column: 'status', time_column: 'ordered_at' });
});

test('a new metric counts over the table time column and is named for when it was added', () => {
  const metric = blankMetric(table);
  expect(metric.time_column).toBe('ordered_at');
  expect(metricAdd(table, metric, 36)).toEqual({
    kind: 'metric.add',
    table: 'dw.orders',
    name: 'user_10',
    definition: metric,
  });
});

test('a term edit carries its meaning and its other words', () => {
  const term = { term: 'gmv', meaning: '', synonyms: [] } as unknown as TermKnowledge;
  expect(termUpdate(term, { meaning: 'gross value', synonyms: 'sales, volume' })).toEqual({
    kind: 'term.update',
    term: 'gmv',
    meaning: 'gross value',
    synonyms: ['sales', 'volume'],
  });
});

test('U04: a term edit sends only what changed; of a defined concept never its meaning', () => {
  const plain = { term: 'gmv', meaning: 'gross', synonyms: ['sales'] } as unknown as TermKnowledge;
  expect(termUpdate(plain, { meaning: 'gross', synonyms: 'sales, volume' })).toEqual({
    kind: 'term.update',
    term: 'gmv',
    synonyms: ['sales', 'volume'],
  });
  expect(termUpdate(plain, { meaning: 'gross', synonyms: 'sales' })).toBeNull();
  const defined = {
    ...plain,
    term: 'VIP',
    structure: { table: null, conditions: [], related_rows: [], unmapped: [] },
  } as TermKnowledge;
  // The server refuses a meaning for a defined concept (edit.TermUpdate): it is defined again.
  expect(termUpdate(defined, { meaning: 'other', synonyms: '우수' })).toEqual({
    kind: 'term.update',
    term: 'VIP',
    synonyms: ['우수'],
  });
  expect(termUpdate(defined, { synonyms: 'sales' })).toBeNull();
});

test('a definition made again keeps what its sentence does not say of the term it replaces', () => {
  const structure = { table: null, conditions: [], related_rows: [], unmapped: [] };
  const found = {
    name: '역세권',
    meaning: '역 500m 안',
    structure,
    refers: [],
    parent: null,
    mapped: true,
  };
  const before = {
    term: '역세권',
    meaning: '역 근처',
    synonyms: ['station area'],
    refers: [{ table: 't', column: 'c' }],
    i18n: { en: { label: 'Station area' } },
    meaning_id: 'm1',
    default_scope: true,
    source: 'conversation:1',
    added_by: 'a',
    added_at: '2026-01-01T00:00:00Z',
  } as unknown as TermKnowledge;
  const now = new Date('2026-11-24T00:00:00Z');
  const change = definitionAdd(found, { name: '역세권', synonyms: 'station area' }, now, before);
  expect(change).toEqual({
    kind: 'term.add',
    term: {
      term: '역세권',
      meaning: '역 500m 안',
      synonyms: ['station area'],
      refers: [],
      structure,
      i18n: { en: { label: 'Station area' } },
      meaning_id: 'm1',
      default_scope: true,
      source: '',
      added_by: '',
      added_at: now.toISOString(),
    },
  });
  // A new one has none of another's.
  const fresh = definitionAdd(found, { name: '역세권', synonyms: '' }, now);
  expect(fresh.kind === 'term.add' && fresh.term).not.toHaveProperty('i18n');
});

test('a kind confirmed goes onto the latest version of the term, the one in the draft in its place', () => {
  const structure = { table: null, conditions: [], related_rows: [], unmapped: [] };
  const kept = {
    term: '역세권',
    meaning: 'old',
    synonyms: [],
    refers: [],
    structure: { ...structure, broader: ['상권'] },
  } as unknown as TermKnowledge;
  const again = { ...kept, meaning: 'new', structure };
  const other = { kind: 'term.remove', term: 'x' } as const;
  expect(kindOfChange([other], [kept], '역세권', '좋은 지역')).toEqual({
    index: null,
    change: {
      kind: 'term.add',
      term: { ...kept, structure: { ...structure, broader: ['상권', '좋은 지역'] } },
    },
  });
  expect(
    kindOfChange([{ kind: 'term.add', term: again }, other], [kept], '역세권', '좋은 지역'),
  ).toEqual({
    index: 0,
    change: {
      kind: 'term.add',
      term: { ...again, structure: { ...structure, broader: ['좋은 지역'] } },
    },
  });
  expect(kindOfChange([], [{ ...kept, structure: null }], '역세권', '좋은 지역')).toBeNull();
});

test('a concept edit is its names when changed, then its merge when chosen', () => {
  expect(conceptChanges(concept, { label: 'Customer', synonyms: 'buyer', into: '' })).toEqual([]);
  expect(conceptChanges(concept, { label: 'Client', synonyms: 'buyer', into: 'account' })).toEqual([
    { kind: 'concept.update', concept: 'customer', label: 'Client', synonyms: ['buyer'] },
    { kind: 'concept.merge', concept: 'customer', into: 'account' },
  ]);
});

test('columns bind once a table and a column are chosen', () => {
  expect(toggleColumn(['a'], 'b')).toEqual(['a', 'b']);
  expect(toggleColumn(['a', 'b'], 'a')).toEqual(['b']);
  expect(conceptBind('customer', '', ['a'])).toEqual([]);
  expect(conceptBind('customer', 'dw.orders', [])).toEqual([]);
  expect(conceptBind('customer', 'dw.orders', ['a'])).toEqual([
    { kind: 'concept.bind', concept: 'customer', table: 'dw.orders', columns: ['a'] },
  ]);
});

test('a new concept needs a free identifier and a name, then binds its first columns', () => {
  expect(newConceptCheck('customer', 'Customer', [concept])).toEqual({ taken: true, valid: false });
  expect(newConceptCheck('Store', 'Store', [concept]).valid).toBe(false);
  expect(newConceptCheck('s', 'Store', [concept]).valid).toBe(false);
  expect(newConceptCheck('store', ' ', [concept]).valid).toBe(false);
  expect(newConceptCheck('store_1', 'Store', [concept])).toEqual({ taken: false, valid: true });
  expect(
    conceptAdd({
      name: 'store',
      label: ' Store ',
      synonyms: 'shop',
      table: 'dw.orders',
      columns: ['a'],
    }),
  ).toEqual([
    { kind: 'concept.add', name: 'store', label: 'Store', synonyms: ['shop'] },
    { kind: 'concept.bind', concept: 'store', table: 'dw.orders', columns: ['a'] },
  ]);
});
