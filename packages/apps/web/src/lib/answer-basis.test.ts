import { answerBasis, answerTables } from './answer-basis';
import type { KnowledgeSnapshot, MetricKnowledge } from './knowledge';
import type { Answer } from './questions';

const metric = (id: string, label: string, over: Partial<MetricKnowledge> = {}) =>
  ({
    id,
    label,
    table: 'db.orders',
    aggregation: 'sum',
    target_column: 'amount',
    ...over,
  }) as MetricKnowledge;

test('a measure that is a ratio names the metric it is divided by', () => {
  const snapshot = {
    tables: [],
    joins: [],
    metrics: [
      metric('db.orders.amount_per_buyer', '구매자당 금액', { divide_by: 'db.orders.buyers' }),
      metric('db.orders.buyers', '구매자 수', { aggregation: 'count_distinct' }),
      metric('db.orders.amount', '금액'),
    ],
  } as unknown as KnowledgeSnapshot;
  const answer = {
    sql: '',
    spec: {
      measures: [
        // The metric divides by itself; the question divides another.
        { label: '구매자당 금액', metric: 'db.orders.amount_per_buyer', divide_by: null },
        { label: '금액 비율', metric: 'db.orders.amount', divide_by: 'db.orders.buyers' },
        { label: '금액', metric: 'db.orders.amount', divide_by: null },
      ],
      dimensions: [],
      period: null,
      reason: '',
    },
  } as unknown as Answer;
  expect(answerBasis(answer, snapshot).measures.map((m) => m.denominator)).toEqual([
    '구매자 수',
    '구매자 수',
    undefined,
  ]);
});

test('what an answer read is what it recorded: tables and joins by their names then, rules said or not recorded', () => {
  const read = {
    knowledge_version: 7,
    tables: [
      { id: 'db.orders', label: 'Orders' },
      { id: 'db.users', label: 'Users' },
    ],
    joins: [{ child: 'db.orders.user_id', parent: 'db.users.id', join: 'j1' }],
    joins_complete: false,
    rules: [
      {
        how: 'excluded',
        table: 'db.orders',
        table_label: 'Orders',
        column: 'test',
        column_label: 'Test',
        value: 'Y',
      },
      { how: 'hidden', table: '', table_label: '', column: '', column_label: '', value: '' },
    ],
    periods: [{ table: 'db.orders', key: 'day', start: null, end: null, how: 'period.latest' }],
    filters: [
      { table: 'db.orders', column: 'channel', column_label: 'Channel', op: '=', values: ['web'] },
    ],
  };
  const basis = answerBasis({ sql: 'SELECT 1', spec: null, read } as unknown as Answer, undefined);
  expect(basis.read).toEqual({
    tables: [
      { id: 'db.orders', label: 'Orders', lane: undefined },
      { id: 'db.users', label: 'Users', lane: undefined },
    ],
    joins: [{ from: 'Orders', to: 'Users', on: 'Orders.user_id = Users.id' }],
    joinsComplete: false,
    conditions: ['Channel = web'],
    rules: ['Orders · Test = Y', '볼 수 없는 규칙이 적용됨'],
    periods: ['Orders · 최신 파티션'],
    ratios: [],
    version: 7,
  });
  expect(answerTables({ read } as unknown as Answer)).toEqual(['db.orders', 'db.users']);
  // SQL a model wrote does not record rules; none were is not the same.
  const direct = answerBasis(
    { spec: null, read: { ...read, rules: null } } as unknown as Answer,
    undefined,
  );
  expect(direct.read!.rules).toBeNull();
  expect(answerBasis({ spec: null, read: null } as unknown as Answer, undefined).read).toBeNull();
  expect(answerTables({ read: null } as unknown as Answer)).toEqual([]);
});

test('internal table ids retain readable join labels and dotted column paths', () => {
  const a = 'table_' + 'a'.repeat(32);
  const b = 'table_' + 'b'.repeat(32);
  const answer = {
    spec: null,
    read: {
      knowledge_version: 3,
      tables: [
        { id: a, label: 'Orders' },
        { id: b, label: 'Users' },
      ],
      joins: [{ child: `${a}.payload.user_id`, parent: `${b}.id`, join: 'j1' }],
      joins_complete: true,
      rules: [],
      periods: [],
      filters: [],
      ratios: [],
    },
  } as unknown as Answer;
  expect(answerBasis(answer, undefined).read?.joins).toEqual([
    { from: 'Orders', to: 'Users', on: 'Orders.payload.user_id = Users.id' },
  ]);
  expect(answerTables(answer)).toEqual([a, b]);
});

test('a ratio the answer computed says what it divided by, read off its SQL', () => {
  const side = (over: object) => ({
    aggregation: 'count_distinct',
    column: 'club.members.member_id',
    column_label: '회원 ID',
    tables: [{ id: 'club.members', label: '회원' }],
    condition: '',
    sql: '',
    ...over,
  });
  const read = {
    knowledge_version: 3,
    tables: [],
    joins: [],
    joins_complete: true,
    rules: [],
    periods: [],
    filters: [],
    ratios: [
      {
        // The stored shape: the SQL's alias, and its place among the answer's columns.
        column: 'm0',
        position: 1,
        numerator: side({
          aggregation: 'count',
          column: '',
          column_label: '',
          tables: [{ id: 'club.visits', label: '방문' }],
          condition: 'COUNT(*) >= 2',
        }),
        denominator: side({
          tables: [
            { id: 'club.members', label: '회원' },
            { id: 'club.visits', label: '방문' },
          ],
          rows_from: { id: 'club.visits', label: '방문' },
        }),
      },
      // Recorded before positions were kept: no label, and never the alias.
      { column: 'm1', numerator: side({}), denominator: side({ aggregation: '', sql: 'a - b' }) },
    ],
  };
  const basis = answerBasis(
    {
      sql: 'SELECT 1',
      spec: null,
      read,
      columns: ['클럽', '재방문 비율(share)'],
    } as unknown as Answer,
    undefined,
  );
  expect(basis.read!.ratios).toEqual([
    {
      label: '재방문 비율(share)',
      numerator: '행 수 · 방문 · COUNT(*) >= 2인 것만',
      // Driven from the visits: the members who visited, whatever it joins.
      denominator: '고유 수 회원 ID · 방문',
    },
    { label: undefined, numerator: '고유 수 회원 ID · 회원', denominator: 'a - b' },
  ]);
  // An answer recorded before ratios were: none said.
  const before = { ...read, ratios: undefined };
  expect(
    answerBasis({ spec: null, read: before } as unknown as Answer, undefined).read!.ratios,
  ).toEqual([]);
});

test('how far apart values lie is told by what it is divided by, never by its code', () => {
  const side = (aggregation: string) => ({
    aggregation,
    column: 'plant.checks.heat',
    column_label: '열',
    tables: [{ id: 'plant.checks', label: '점검' }],
    condition: '',
    sql: '',
  });
  const told = (aggregation: string) => {
    const ratio = { column: 'm0', numerator: side(aggregation), denominator: side('avg') };
    const read = { knowledge_version: 3, tables: [], joins: [], joins_complete: true };
    const answer = {
      spec: null,
      read: { ...read, rules: [], periods: [], filters: [], ratios: [ratio] },
    };
    return answerBasis(answer as unknown as Answer, undefined).read!.ratios[0].numerator;
  };
  expect(['var_pop', 'var_samp', 'stddev_pop', 'stddev_samp'].map(told)).toEqual([
    '분산(개수로 나눔) 열 · 점검',
    '분산(개수보다 하나 적은 수로 나눔) 열 · 점검',
    '표준편차(개수로 나눔) 열 · 점검',
    '표준편차(개수보다 하나 적은 수로 나눔) 열 · 점검',
  ]);
});
