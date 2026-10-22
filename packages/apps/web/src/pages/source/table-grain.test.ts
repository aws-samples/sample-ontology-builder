import { beforeAll, expect, test } from 'vitest';
import i18n from '../../i18n';
import { initialKnowledge, type ConceptKnowledge, type TableKnowledge } from '../../lib/knowledge';
import { tableGrain } from './table-grain';

beforeAll(async () => {
  await i18n.loadLanguages(['en', 'ja']);
});
const form = (label: string) => ({
  label,
  description: '',
  synonyms: [],
  origin: 'generated' as const,
  basis: '',
  needs_review: false,
});
const vendor = (): TableKnowledge => ({
  id: 'db.vendor',
  source_id: 'source',
  database: 'db',
  description: '',
  role: 'dimension',
  temporal_partition_keys: [],
  latest_partition: {},
  rows: null,
  key_columns: ['vendor_id'],
  key_verified: true,
  name: 'vendor',
  label: '공급업체',
  grain: '공급업체 1곳당 한 행',
  grain_columns: ['vendor_id'],
  i18n: { en: form('Vendor'), ja: form('仕入先') },
  columns: [
    {
      name: 'vendor_id',
      type: 'varchar',
      role: 'identifier',
      description: '',
      synonyms: [],
      unit: null,
      partition_key: false,
      code_domain: null,
      values: [],
      excludes_rows_when: null,
      excluded_rows: null,
      label: '공급업체 ID',
      i18n: { en: form('Vendor ID'), ja: form('仕入先ID') },
    },
  ],
});

test('a stated one-entity grain uses its existing translated name', () => {
  const table = vendor(),
    snapshot = initialKnowledge('p');
  expect(tableGrain(table, snapshot, 'en')).toBe('One Vendor');
  expect(tableGrain(table, snapshot, 'ja')).toBe('仕入先単位');
  expect(tableGrain(table, snapshot, 'ko')).toBe('공급업체 1곳당 한 행');
  table.grain = '공급업체 한 곳';
  expect(tableGrain(table, snapshot, 'en')).toBe('One Vendor');
});

test('a declared product-vendor combination keeps both entities', () => {
  const table = { ...vendor(), label: '매핑', grain: '제품 한 개와 공급업체 한 곳의 조합' };
  const snapshot = initialKnowledge('p');
  snapshot.concepts = [
    {
      name: 'product',
      label: '제품',
      synonyms: [],
      identifiers: [],
      key_size: 0,
      problems: [],
      bindings: [
        {
          table: table.id,
          columns: ['vendor_id'],
          identity: false,
          aligned: true,
          join: null,
          coverage: null,
        },
      ],
      i18n: { en: form('Product') },
    },
    {
      name: 'vendor',
      label: '공급업체',
      synonyms: [],
      identifiers: [],
      key_size: 0,
      problems: [],
      bindings: [
        {
          table: table.id,
          columns: ['vendor_id'],
          identity: false,
          aligned: true,
          join: null,
          coverage: null,
        },
      ],
      i18n: { en: form('Vendor') },
    },
  ] as ConceptKnowledge[];
  expect(tableGrain(table, snapshot, 'en')).toBe('One combination of Product and Vendor');
});

test('unrecognized prose uses explicit grain columns without guessing an entity', () => {
  const table = { ...vendor(), grain: '업무 처리 기준에 따른 상세 기록' };
  expect(tableGrain(table, initialKnowledge('p'), 'en')).toBe('Defined by Vendor ID');
});

test('keys alone do not justify inventing a row description', () => {
  const table = {
    ...vendor(),
    grain: '별도 계약으로 정한 상세 기록',
    grain_columns: [],
    key_columns: ['vendor_id'],
    key_verified: true,
  };
  expect(tableGrain(table, initialKnowledge('p'), 'en')).toBeNull();
  expect(table.grain).toBe('별도 계약으로 정한 상세 기록');
});

test('ambiguous names use the recorded grain columns rather than an arbitrary translation', () => {
  const table = vendor(),
    snapshot = initialKnowledge('p');
  snapshot.concepts = [
    {
      name: 'supplier',
      label: '공급업체',
      synonyms: [],
      identifiers: [],
      key_size: 0,
      problems: [],
      bindings: [
        {
          table: table.id,
          columns: ['vendor_id'],
          identity: false,
          aligned: true,
          join: null,
          coverage: null,
        },
      ],
      i18n: { en: form('Supplier') },
    },
  ] as ConceptKnowledge[];
  expect(tableGrain(table, snapshot, 'en')).toBe('Defined by Vendor ID');
});
