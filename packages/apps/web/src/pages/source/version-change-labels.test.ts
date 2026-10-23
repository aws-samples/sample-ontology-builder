import {
  initialKnowledge,
  type ConceptKnowledge,
  type Reached,
  type TableKnowledge,
} from '../../lib/knowledge';
import { changeLabels } from './version-change-labels';

const tableId = `table_${'a'.repeat(32)}`;
const relationId = `agent_error>device:${tableId}.deviceid`;
const concept = (name: string, label: string): ConceptKnowledge => ({
  name,
  label,
  synonyms: [],
  identifiers: [],
  bindings: [],
  key_size: 0,
  problems: [],
});
const relation: Reached = {
  kind: 'relation',
  how: 'changed',
  id: relationId,
  label: relationId,
  through: '',
};

test('relation names and columns come from the displayed version while the original record stays intact', () => {
  const snapshot = initialKnowledge('p');
  snapshot.concepts = [concept('agent_error', '에이전트 오류'), concept('device', '단말')];
  snapshot.tables = [
    {
      id: tableId,
      name: 'errors',
      label: '오류 기록',
      database: 'db',
      source_id: 's',
      description: '',
      role: 'event',
      grain: '',
      temporal_partition_keys: [],
      latest_partition: {},
      rows: null,
      key_columns: [],
      key_verified: false,
      columns: [
        {
          name: 'deviceid',
          label: '단말 식별자',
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
        },
      ],
    } satisfies TableKnowledge,
  ];
  snapshot.concept_relations = [
    {
      id: relationId,
      subject: 'agent_error',
      object: 'device',
      table: tableId,
      columns: ['deviceid'],
      label: '',
      join: null,
      coverage: 1,
    },
  ];
  expect(changeLabels(snapshot, [relation], 'ko')(relation)).toEqual({
    title: '에이전트 오류 → 단말',
    context: '오류 기록 · 단말 식별자',
  });
  expect(relation.id).toBe(relationId);
  expect(relation.label).toBe(relationId);
});

test('removed relations use labels recorded in that version even without a snapshot', () => {
  const removed = { ...relation, how: 'removed' as const };
  const records: Reached[] = [
    removed,
    { kind: 'concept', id: 'agent_error', label: 'Old Agent', how: 'removed', through: '' },
    { kind: 'concept', id: 'device', label: 'Old Device', how: 'removed', through: '' },
  ];
  expect(changeLabels(undefined, records)(removed).title).toBe('Old Agent → Old Device');
});

test('unknown relationship formats keep their recorded label instead of guessing a connection', () => {
  const unknown = { ...relation, id: 'opaque:relationship', label: 'Archived relationship' };
  expect(changeLabels(undefined, [unknown])(unknown)).toEqual({
    title: 'Archived relationship',
    context: '',
  });
});

test('display language is explicit when resolving concept labels', () => {
  const snapshot = initialKnowledge('p');
  snapshot.concepts = [concept('agent_error', '에이전트 오류'), concept('device', '단말')].map(
    (item, i) => ({
      ...item,
      i18n: {
        en: {
          label: i === 0 ? 'Agent error' : 'Device',
          description: '',
          synonyms: [],
          origin: 'generated',
          basis: '',
          needs_review: false,
        },
      },
    }),
  );
  expect(changeLabels(snapshot, [relation], 'en')(relation).title).toBe('Agent error → Device');
  expect(changeLabels(snapshot, [relation], 'ko')(relation).title).toBe('에이전트 오류 → 단말');
});

const forms = (en: string, ja: string) =>
  Object.fromEntries(
    Object.entries({ en, ja }).map(([language, label]) => [
      language,
      {
        label,
        description: '',
        synonyms: [],
        origin: 'generated' as const,
        basis: '',
        needs_review: false,
      },
    ]),
  );

test('metrics and learned terms use translations from the historical snapshot by stable ID', () => {
  const snapshot = initialKnowledge('p');
  snapshot.metrics = [
    {
      id: 'addresses:count',
      name: 'address_count',
      label: '주소 수',
      description: '',
      synonyms: [],
      table: tableId,
      aggregation: 'count',
      target_column: null,
      filters: [],
      time_column: null,
      unknowns: [],
      status: 'valid',
      problems: [],
      proposed: null,
      i18n: forms('Address count', '住所数'),
    },
  ];
  snapshot.terms = [
    {
      term: '고객',
      meaning: '구매한 사람',
      refers: [],
      synonyms: [],
      source: 'conversation',
      added_by: 'user',
      added_at: '',
      i18n: forms('Customer', '顧客'),
    },
  ];
  const metric: Reached = {
    kind: 'metric',
    id: 'addresses:count',
    label: '이전 주소 수',
    how: 'changed',
    through: '',
  };
  const term: Reached = { kind: 'term', id: '고객', label: '고객', how: 'added', through: '' };
  for (const [language, titles] of [
    ['ja', ['住所数', '顧客']],
    ['en', ['Address count', 'Customer']],
    ['ko', ['주소 수', '고객']],
  ] as const) {
    const labelFor = changeLabels(snapshot, [metric, term], language);
    expect([labelFor(metric).title, labelFor(term).title]).toEqual(titles);
  }
  // Neither a missing snapshot nor a removed record may borrow a similarly named metric.
  const removed = { ...metric, id: 'removed:count', label: '주소 수', how: 'removed' as const };
  expect(changeLabels(snapshot, [removed], 'ja')(removed)).toEqual({
    title: '주소 수',
    context: '',
  });
  expect(changeLabels(undefined, [metric], 'ja')(metric).title).toBe('이전 주소 수');
  expect(metric.label).toBe('이전 주소 수');
  expect(term.id).toBe('고객');
});
