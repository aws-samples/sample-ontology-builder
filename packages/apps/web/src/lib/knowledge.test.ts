import {
  changeFamily,
  overlapGroups,
  overlapSubject,
  type ChangeSet,
  changeTables,
  describeChange,
  proposalAnswer,
  proposalChoices,
  proposalKey,
  proposalsOf,
  type Change,
  describeMetric,
  metricDifferences,
  type KnowledgeSnapshot,
  tableOwnTitle,
  tableTitle,
  type MetricKnowledge,
  type TableKnowledge,
} from './knowledge';

const titled = (label: string) => tableTitle({ name: 'raw_name', label } as TableKnowledge);

test('a label that runs into a description is cut to its name', () => {
  expect(titled('ASR 공통캐릭터마스터 - 캐릭터 생성일, 레벨 등')).toBe('ASR 공통캐릭터마스터');
  expect(titled('공통환불내역 테이블로, 결제 취소를 담는다')).toBe('공통환불내역');
  expect(titled('매출 트랜잭션')).toBe('매출 트랜잭션');
  expect(titled('')).toBe('raw_name');
});

test("a table's own title leaves out the source it is of", () => {
  const table = { name: 'raw_name', label: '주문', source_name: 'Shop' } as TableKnowledge;
  expect(tableTitle(table)).toBe('주문 · Shop');
  expect(tableOwnTitle(table)).toBe('주문');
  // Its raw name in brackets is not repeated (it is shown beside the title); other words are.
  const own = (label: string) => tableOwnTitle({ name: 'raw_name', label } as TableKnowledge);
  expect(own('고객사 그룹 (RAW_NAME)')).toBe('고객사 그룹');
  expect(titled('고객사 그룹 (RAW_NAME)')).toBe('고객사 그룹 (RAW_NAME)');
  expect(own('고객사 그룹 (본사)')).toBe('고객사 그룹 (본사)');
  expect(own('(raw_name)')).toBe('raw_name');
});

test('a proposal shows the parts it changes, even when the one-line definition reads the same', () => {
  const table = {
    columns: [
      { name: 'refund_dtm', label: '환불일시' },
      { name: 'base_dt', label: '기준일자' },
    ],
  } as TableKnowledge;
  const now = {
    aggregation: 'count_distinct',
    target_column: 'txn_id',
    filters: [{ column: 'refund_dtm', op: '>', value: '0' }],
    time_column: 'refund_dtm',
  } as MetricKnowledge;
  const proposed = { ...now, filters: [], time_column: 'base_dt' } as MetricKnowledge;
  expect(metricDifferences(now, proposed, table)).toEqual([
    { what: '조건', now: '환불일시(refund_dtm) > 0', proposed: '없음' },
    { what: '시간 기준', now: '환불일시(refund_dtm)', proposed: '기준일자(base_dt)' },
  ]);
});

test('a proposal of another label alone shows the label', () => {
  const now = {
    label: '활성 유저 수',
    aggregation: 'count_distinct',
    target_column: 'user_id',
    filters: [],
    time_column: 'day',
  } as unknown as MetricKnowledge;
  const proposed = { ...now, label: '활성 유저 수 (누적)' } as MetricKnowledge;
  expect(metricDifferences(now, proposed, undefined)).toEqual([
    { what: '이름', now: '활성 유저 수', proposed: '활성 유저 수 (누적)' },
  ]);
});

// A ratio metric: a sum over one table divided by a count metric of another.
const shop = {
  id: 'db.orders',
  columns: [{ name: 'amount', label: '금액' }],
} as TableKnowledge;
const counted = (id: string, label: string) =>
  ({
    id,
    label,
    aggregation: 'count_distinct',
    target_column: 'member_id',
    filters: [],
  }) as unknown as MetricKnowledge;
const perMember = {
  id: 'db.orders.amount_per_member',
  label: '회원당 금액',
  table: 'db.orders',
  aggregation: 'sum',
  target_column: 'amount',
  filters: [],
  time_column: null,
  divide_by: 'db.members.buyers',
} as unknown as MetricKnowledge;
const ratioMetrics = [
  perMember,
  counted('db.members.buyers', '구매 회원 수'),
  counted('db.members.visitors', '방문 회원 수'),
];

test('a ratio metric is explained with its denominator, not as its numerator alone', () => {
  expect(describeMetric(perMember, shop, ratioMetrics)).toBe('금액 합계 ÷ 구매 회원 수');
  // Without the other metrics at hand the denominator is still named, by its id.
  expect(describeMetric(perMember, shop)).toBe('금액 합계 ÷ buyers');
});

test('a proposal that changes only the denominator shows that difference', () => {
  const proposed = { ...perMember, divide_by: 'db.members.visitors' };
  expect(metricDifferences(perMember, proposed, shop, ratioMetrics)).toEqual([
    { what: '분모', now: '구매 회원 수', proposed: '방문 회원 수' },
  ]);
  expect(
    metricDifferences(perMember, { ...perMember, divide_by: null }, shop, ratioMetrics),
  ).toEqual([{ what: '분모', now: '구매 회원 수', proposed: '없음' }]);
});

test('a change to the denominator says so in the review', () => {
  const snapshot = { tables: [shop], metrics: ratioMetrics } as unknown as KnowledgeSnapshot;
  expect(
    describeChange(
      { kind: 'metric.update', metric: perMember.id, divide_by: 'db.members.visitors' },
      snapshot,
    ),
  ).toBe('지표 회원당 금액: 분모 → 방문 회원 수');
  expect(
    describeChange(
      { kind: 'metric.update', metric: perMember.id, clear_divide_by: true },
      snapshot,
    ),
  ).toBe('지표 회원당 금액: 분모 없앰');
});

describe('reviewing what waits', () => {
  const table = {
    id: 'shop.orders',
    rows: 1000,
    role: 'event',
    columns: [
      { name: 'channel', proposed_exclusion: 'test', proposed_exclusion_scope: 'row' },
      { name: 'region', proposed_no_value_marker: 'NONE' },
      { name: 'reason', excludes_rows_when: 'fraud', proposed_exclusion_scope: 'entity' },
    ],
  } as unknown as TableKnowledge;
  const metric = {
    id: 'shop.orders:revenue',
    table: 'shop.orders',
    proposed: {},
  } as MetricKnowledge;
  const proposals = proposalsOf([table], [metric]);

  test('each proposal is answered by the change taking it, or by the one keeping what is in force', () => {
    expect(proposals.map((p) => p.kind)).toEqual([
      'metric',
      'exclusion',
      'no_value',
      'exclusion_scope',
    ]);
    expect(proposals.map((p) => proposalChoices(p))).toEqual([
      {
        accept: { kind: 'proposal.accept', metric: 'shop.orders:revenue' },
        reject: { kind: 'proposal.reject', metric: 'shop.orders:revenue' },
      },
      {
        accept: {
          kind: 'exclusion.set',
          table: 'shop.orders',
          column: 'channel',
          value: 'test',
          scope: 'row',
        },
        reject: { kind: 'exclusion.reject', table: 'shop.orders', column: 'channel' },
      },
      {
        accept: {
          kind: 'column.update',
          table: 'shop.orders',
          column: 'region',
          no_value_marker: 'NONE',
        },
        reject: {
          kind: 'column.update',
          table: 'shop.orders',
          column: 'region',
          declined_no_value_marker: 'NONE',
        },
      },
      {
        accept: {
          kind: 'exclusion.set',
          table: 'shop.orders',
          column: 'reason',
          value: 'fraud',
          scope: 'entity',
        },
        reject: {
          kind: 'exclusion.set',
          table: 'shop.orders',
          column: 'reason',
          value: 'fraud',
          scope: 'row',
        },
      },
    ]);
  });

  test('how a proposal was answered is read from the draft, whatever else it holds', () => {
    const [m, e, n] = proposals;
    const draft = [
      { kind: 'term.remove', term: 'VIP' },
      proposalChoices(m).accept,
      proposalChoices(e).reject,
    ] as Change[];
    expect([m, e, n].map((p) => proposalAnswer(p, draft))).toEqual(['accept', 'reject', null]);
    expect(new Set(proposals.map(proposalKey)).size).toBe(4);
  });

  test('a change reaches the tables it names, through a metric, a term, a join or a concept', () => {
    const snapshot = {
      tables: [],
      metrics: [{ id: 'shop.orders:revenue', table: 'shop.orders' }],
      joins: [{ id: 'j1', child_table: 'shop.orders', parent_table: 'shop.customers' }],
      terms: [
        { term: 'VIP', refers: [{ table: 'shop.customers', column: 'tier' }, { table: null }] },
      ],
      concepts: [
        { name: 'customer', bindings: [{ table: 'shop.customers' }, { table: 'shop.orders' }] },
      ],
    } as unknown as KnowledgeSnapshot;
    const reach = (change: object) => changeTables(change as Change, snapshot);
    expect(reach({ kind: 'metric.update', metric: 'shop.orders:revenue' })).toEqual([
      'shop.orders',
    ]);
    expect(reach({ kind: 'term.update', term: 'VIP' })).toEqual(['shop.customers']);
    expect(reach({ kind: 'join.remove', join: 'j1' })).toEqual(['shop.orders', 'shop.customers']);
    expect(reach({ kind: 'concept.update', concept: 'customer' })).toEqual([
      'shop.customers',
      'shop.orders',
    ]);
    expect(
      reach({ kind: 'exclusion.set', table: 'shop.returns', column: 'x', value: null }),
    ).toEqual(['shop.returns']);
    expect(reach({ kind: 'concept.add', name: 'x', label: 'x', synonyms: [] })).toEqual([]);
  });

  test('a change is of one family: words, metrics, rules, or the shape of the knowledge', () => {
    const family = (change: object) => changeFamily(change as Change);
    expect(family({ kind: 'term.add' })).toBe('word');
    expect(family({ kind: 'proposal.reject' })).toBe('metric');
    expect(family({ kind: 'exclusion.reject' })).toBe('rule');
    expect(family({ kind: 'column.update', declined_no_value_marker: 'x' })).toBe('rule');
    expect(family({ kind: 'column.update', label: 'x' })).toBe('shape');
    expect(family({ kind: 'join.remove' })).toBe('shape');
  });
});

test('sets that speak of one thing are gathered by it, said the same or not, and named in words', () => {
  const set = (id: string, changes: object[]) => ({ id, changes }) as unknown as ChangeSet;
  const exclude = { kind: 'exclusion.set', table: 'db.orders', column: 'channel', value: 'test' };
  const groups = overlapGroups([
    set('a', [exclude, { kind: 'term.update', term: 'VIP', meaning: 'gold' }]),
    set('b', [exclude]),
    set('c', [{ kind: 'term.update', term: 'VIP', meaning: 'gold and silver' }]),
    set('d', [{ kind: 'term.remove', term: 'churn' }]),
  ]);
  expect(groups.map((g) => [g.key, g.entries.map((e) => e.set.id), g.same])).toEqual([
    ['column:db.orders.channel', ['a', 'b'], true],
    ['term:VIP', ['a', 'c'], false],
  ]);
  const snapshot = {
    tables: [
      {
        id: 'db.orders',
        name: 'orders',
        label: 'Orders',
        columns: [{ name: 'channel', label: 'Channel' }],
      },
    ],
    metrics: [],
  } as unknown as KnowledgeSnapshot;
  expect(overlapSubject('column:db.orders.channel', snapshot)).toMatch(/^컬럼 Orders · Channel/);
  expect(overlapSubject('term:VIP', snapshot)).toBe('용어 VIP');
});

test('a definition pair measured apart and undecided is a proposal whose two answers decide either side', () => {
  const metric = (id: string, table: string) =>
    ({ id, label: id, table, filters: [] }) as unknown as MetricKnowledge;
  const tables = [
    { id: 't.a', columns: [] },
    { id: 't.b', columns: [] },
  ] as unknown as TableKnowledge[];
  const pair = (more: object) => ({
    metrics: ['t.a.n', 't.b.n'] as [string, string],
    days: [],
    agree: false,
    smaller: null,
    decided: null,
    ...more,
  });
  const metrics = [metric('t.a.n', 't.a'), metric('t.b.n', 't.b')];
  const [found] = proposalsOf(tables, metrics, [pair({})]);
  expect(found.kind).toBe('definition_pair');
  expect(proposalChoices(found)).toEqual({
    accept: { kind: 'definition.decide', metrics: ['t.a.n', 't.b.n'], metric: 't.a.n' },
    reject: { kind: 'definition.decide', metrics: ['t.a.n', 't.b.n'], metric: 't.b.n' },
  });
  // Equal on every day, not measured, decided, or of a metric not shown: no proposal.
  for (const more of [{ agree: true }, { agree: null }, { decided: 't.a.n' }])
    expect(proposalsOf(tables, metrics, [pair(more)])).toEqual([]);
  expect(proposalsOf(tables, metrics.slice(0, 1), [pair({})])).toEqual([]);
});

test('metric explanations translate target, filter and denominator labels together', async () => {
  const { default: i18n } = await import('../i18n');
  const form = (label: string) => ({
    label,
    description: '',
    synonyms: [],
    origin: 'generated' as const,
    basis: '',
    needs_review: false,
  });
  const table = {
    ...shop,
    columns: [
      { ...shop.columns[0], i18n: { en: form('Amount'), ja: form('金額') } },
      {
        ...shop.columns[0],
        name: 'active',
        label: '활성 여부',
        i18n: { en: form('Active'), ja: form('有効') },
      },
    ],
  };
  const metric = { ...perMember, filters: [{ column: 'active', op: '=', value: 'true' }] };
  const denominator = { ...ratioMetrics[1], i18n: { en: form('Buyers'), ja: form('購入者数') } };
  try {
    await i18n.changeLanguage('en');
    expect(describeMetric(metric, table, [denominator])).toBe(
      'Amount Sum · Active = true ÷ Buyers',
    );
    await i18n.changeLanguage('ja');
    const japanese = describeMetric(metric, table, [denominator]);
    expect(japanese).toContain('有効 = true');
    expect(japanese).toContain('÷ 購入者数');
    expect(japanese).not.toMatch(/[가-힣]/);
  } finally {
    await i18n.changeLanguage('ko');
  }
});
