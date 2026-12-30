import type { Page } from '@playwright/test';

// A made-up online shop, rich enough to show every part of a project's page: tables,
// joins, concepts, metrics, versions, changes to review, and a conversation whose answers
// are a trend by group, a breakdown with shares, and one figure. Nothing here is any
// real company's data.

// The values seen in a code column, as an analysis samples them.
const SEEN: Record<string, string[]> = {
  channel: ['web', 'app', 'store'],
  device: ['ios', 'android', 'desktop', 'tablet', 'tv'],
  reason: ['size', 'damaged', 'late'],
  region: ['APAC', 'EMEA', 'AMER'],
  tier: ['gold', 'silver', 'platinum'],
  category: ['apparel', 'home', 'beauty', 'sports', 'books'],
};

const column = (name: string, label: string, role: string, type = 'varchar') => ({
  name,
  type,
  label,
  description: '',
  role,
  synonyms: [],
  unit: null,
  partition_key: name === 'day',
  code_domain: null,
  values: role === 'code' ? (SEEN[name] ?? []) : [],
  excludes_rows_when: null,
  excluded_rows: null,
});

const table = (
  id: string,
  label: string,
  role: string,
  rows: number,
  columns: ReturnType<typeof column>[],
) => {
  const [database, name] = id.split('.');
  return {
    id,
    source_id: 's1',
    database,
    name,
    label,
    description: '',
    role,
    grain: '',
    temporal_partition_keys: role === 'event' ? ['day'] : [],
    latest_partition: role === 'event' ? { day: '2026-09-28' } : {},
    rows,
    columns,
    key_columns: ['id'],
    key_verified: true,
  };
};

const tables = [
  table('shop.orders', 'Orders', 'event', 4_812_330, [
    column('id', 'Order', 'identifier'),
    column('day', 'Order day', 'time', 'date'),
    column('customer_id', 'Customer', 'identifier'),
    column('product_id', 'Product', 'identifier'),
    column('channel', 'Channel', 'code'),
    column('amount', 'Amount', 'measure', 'decimal(18,2)'),
  ]),
  table('shop.sessions', 'Sessions', 'event', 38_120_004, [
    column('id', 'Session', 'identifier'),
    column('day', 'Visit day', 'time', 'date'),
    column('customer_id', 'Customer', 'identifier'),
    column('device', 'Device', 'code'),
  ]),
  table('shop.returns', 'Returns', 'event', 211_902, [
    column('id', 'Return', 'identifier'),
    column('day', 'Return day', 'time', 'date'),
    column('order_id', 'Order', 'identifier'),
    column('reason', 'Reason', 'code'),
  ]),
  table('shop.customers', 'Customers', 'dimension', 612_455, [
    column('id', 'Customer', 'identifier'),
    column('region', 'Region', 'code'),
    column('tier', 'Tier', 'code'),
  ]),
  table('shop.products', 'Products', 'dimension', 18_240, [
    column('id', 'Product', 'identifier'),
    column('category', 'Category', 'code'),
    column('brand', 'Brand', 'dimension'),
  ]),
];

const join = (id: string, child: string, parent: string, key: string) => ({
  id,
  child_table: child,
  parent_table: parent,
  pairs: [[key, 'id']],
  parent_conditions: [],
  cardinality: 'N:1',
  inner_safe: true,
  coverage: 0.998,
});

const metric = (
  id: string,
  label: string,
  table: string,
  aggregation: string,
  target: string | null,
) => ({
  id,
  label,
  description: '',
  synonyms: [],
  table,
  aggregation,
  target_column: target,
  filters: [],
  time_column: 'day',
  divide_by: null,
  unknowns: [],
  status: 'valid',
  problems: [],
  proposed: null,
});

const binding = (table: string, column: string, identity: boolean, joinId: string | null) => ({
  table,
  columns: [column],
  identity,
  join: joinId,
  coverage: joinId ? 0.998 : null,
  aligned: true,
});

export const showcaseSnapshot = {
  project_id: 'p1',
  version: 12,
  created_at: '2026-09-28T09:00:00Z',
  tables,
  joins: [
    join('j1', 'shop.orders', 'shop.customers', 'customer_id'),
    join('j2', 'shop.orders', 'shop.products', 'product_id'),
    join('j3', 'shop.sessions', 'shop.customers', 'customer_id'),
    { ...join('j4', 'shop.returns', 'shop.orders', 'order_id') },
  ],
  code_domains: [
    {
      id: 'tiers',
      table: 'shop.customers',
      code_column: 'tier',
      label_column: null,
      conditions: [],
      values: {
        GLD: 'Gold members, the top spenders of the year',
        SLV: 'Silver members',
        PLT: 'Platinum members, invited only',
        STD: 'Standard members',
      },
    },
  ],
  metrics: [
    metric('shop.orders:revenue', 'Revenue', 'shop.orders', 'sum', 'amount'),
    metric('shop.orders:orders', 'Orders', 'shop.orders', 'count', null),
    metric('shop.orders:buyers', 'Buyers', 'shop.orders', 'count_distinct', 'customer_id'),
    metric('shop.sessions:visitors', 'Visitors', 'shop.sessions', 'count_distinct', 'customer_id'),
    metric('shop.returns:returns', 'Returns', 'shop.returns', 'count', null),
  ],
  concepts: [
    {
      name: 'customer',
      label: 'Customer',
      synonyms: ['buyer', 'member'],
      identifiers: ['shop.customers.id', 'shop.orders.customer_id', 'shop.sessions.customer_id'],
      bindings: [
        binding('shop.customers', 'id', true, null),
        binding('shop.orders', 'customer_id', false, 'j1'),
        binding('shop.sessions', 'customer_id', false, 'j3'),
      ],
      key_size: 1,
      problems: [],
    },
    {
      name: 'product',
      label: 'Product',
      synonyms: ['item', 'sku'],
      identifiers: ['shop.products.id', 'shop.orders.product_id'],
      bindings: [
        binding('shop.products', 'id', true, null),
        binding('shop.orders', 'product_id', false, 'j2'),
      ],
      key_size: 1,
      problems: [],
    },
    {
      name: 'order',
      label: 'Order',
      synonyms: [],
      identifiers: ['shop.orders.id', 'shop.returns.order_id'],
      bindings: [
        binding('shop.orders', 'id', true, null),
        binding('shop.returns', 'order_id', false, 'j4'),
      ],
      key_size: 1,
      problems: [],
    },
  ],
  terms: [
    {
      term: 'VIP',
      meaning: 'Customers of the gold and platinum tiers',
      refers: [{ table: 'shop.customers', column: 'tier', values: ['gold', 'platinum'] }],
      synonyms: [],
      source: 'conversation',
      added_by: 'u1',
      added_at: '2026-09-24T00:00:00Z',
    },
  ],
};

const version = (n: number, metrics: number, day: string) => ({
  version: n,
  created_at: `2026-09-${day}T09:00:00Z`,
  origin: n % 3 ? 'analysis' : 'review',
  applied: n % 3 ? 'automatic' : 'approved',
  tables: 5,
  joins: 4,
  metrics,
  valid_metrics: metrics,
  graph_loaded: true,
  status: 'published',
});

const versions = [
  version(12, 5, '28'),
  version(11, 5, '26'),
  version(10, 4, '24'),
  version(9, 4, '21'),
  version(8, 3, '18'),
  version(7, 3, '15'),
  version(6, 2, '12'),
];

const months = ['2026-03-01', '2026-04-01', '2026-05-01', '2026-06-01', '2026-07-01', '2026-08-01'];
const channels: [string, number[]][] = [
  ['web', [182, 196, 214, 205, 238, 261]],
  ['app', [120, 141, 163, 190, 224, 252]],
  ['store', [96, 92, 88, 91, 85, 83]],
];

// What each answer read, as the engine records it: the tables its spec names.
type SpecLike = {
  measures: { metric: string | null }[];
  dimensions: { table: string }[];
  period: { start: string; end: string } | null;
} | null;
const readOf = (spec: SpecLike) => {
  const ids = [
    ...new Set([
      ...(spec?.measures ?? []).flatMap((m) => (m.metric ? [m.metric.split(':')[0]] : [])),
      ...(spec?.dimensions ?? []).map((d) => d.table),
    ]),
  ];
  return {
    knowledge_version: 12,
    tables: ids.map((id) => ({ id, label: tables.find((t) => t.id === id)?.label ?? id })),
    joins: [],
    joins_complete: true,
    rules: [],
    periods: spec?.period
      ? [{ table: ids[0], key: 'day', start: spec.period.start, end: spec.period.end, how: '' }]
      : [],
    filters: [],
  };
};

const asked = (id: string, question: string, answer: Record<string, unknown>, at: string) => ({
  id,
  conversation_id: 'c1',
  question,
  asked_at: at,
  finished_at: at,
  status: 'answered',
  error: '',
  answer: {
    question,
    status: 'answered',
    engine: 'queryspec',
    fallthrough: [],
    sql: "SELECT channel, date_trunc('month', day) AS month, sum(amount) FROM shop.orders GROUP BY 1, 2",
    notes: [],
    message: '',
    clarification: null,
    knowledge_version: 12,
    elapsed_ms: { total: 2310 },
    scanned_bytes: 1_840_000_000,
    read: readOf((answer.spec as SpecLike) ?? null),
    ...answer,
  },
});

const spec = (measures: unknown[], dimensions: unknown[]) => ({
  measures,
  dimensions,
  period: { start: '2026-03-01', end: '2026-08-31' },
  reason: '',
});

// Thirty days of visitors, a weekly rhythm on a rising trend, and one day with no data.
const days = Array.from({ length: 30 }, (_, i) => {
  const day = new Date(Date.UTC(2026, 7, 30 + i)).toISOString().slice(0, 10);
  const value =
    i === 17
      ? null
      : Math.round(52000 + i * 620 + Math.sin(i * 0.9) * 6400 + (i % 7 === 5 ? 9000 : 0));
  return [day, value === null ? null : String(value)];
});

export const showcaseQuestions = [
  asked(
    'q1',
    'Revenue by channel each month since March',
    {
      spec: spec(
        [{ metric: 'shop.orders:revenue', label: 'Revenue', divide_by: null }],
        [
          { table: 'shop.orders', column: 'day', label: 'Month', time_grain: 'month' },
          { table: 'shop.orders', column: 'channel', label: 'Channel', time_grain: null },
        ],
      ),
      columns: ['Month', 'Channel', 'Revenue'],
      rows: months.flatMap((m, i) => channels.map(([c, v]) => [m, c, String(v[i] * 1_000_000)])),
    },
    '2026-09-28T10:00:00Z',
  ),
  asked(
    'q2',
    'Share of orders by product category in August',
    {
      spec: spec(
        [
          { metric: 'shop.orders:orders', label: 'Orders', divide_by: null },
          { metric: null, label: 'Share', divide_by: null, derive: { op: 'share', of: 0 } },
        ],
        [{ table: 'shop.products', column: 'category', label: 'Category', time_grain: null }],
      ),
      columns: ['Category', 'Orders', 'Share'],
      // What the share divides by, as the answer read it off its SQL.
      read: {
        ...readOf({
          measures: [{ metric: 'shop.orders:orders' }],
          dimensions: [{ table: 'shop.products' }],
          period: { start: '2026-08-01', end: '2026-08-31' },
        } as SpecLike),
        ratios: [
          {
            // As an answer records it: the SQL's alias and its place among the columns.
            column: 'm1',
            position: 2,
            numerator: {
              aggregation: 'count',
              column: '',
              column_label: '',
              tables: [{ id: 'shop.orders', label: 'Orders' }],
              rows_from: { id: 'shop.orders', label: 'Orders' },
              condition: '',
              sql: '',
            },
            denominator: {
              aggregation: 'count',
              column: '',
              column_label: '',
              tables: [{ id: 'shop.orders', label: 'Orders' }],
              condition: '',
              sql: '',
            },
          },
        ],
      },
      rows: [
        ['apparel', '184220', '0.3121'],
        ['home', '131904', '0.2235'],
        ['beauty', '98211', '0.1664'],
        ['electronics', '87650', '0.1485'],
        ['sports', '52109', '0.0883'],
        ['books', '36103', '0.0612'],
      ],
    },
    '2026-09-28T10:02:00Z',
  ),
  asked(
    'q4',
    'Daily visitors over the last 30 days',
    {
      spec: spec(
        [{ metric: 'shop.sessions:visitors', label: 'Visitors', divide_by: null }],
        [{ table: 'shop.sessions', column: 'day', label: 'Day', time_grain: 'day' }],
      ),
      columns: ['Day', 'Visitors'],
      rows: days,
    },
    '2026-09-28T10:03:00Z',
  ),
  asked(
    'q3',
    'How many customers bought in the last 30 days?',
    {
      spec: spec([{ metric: 'shop.orders:buyers', label: 'Buyers', divide_by: null }], []),
      columns: ['Buyers'],
      rows: [['148302']],
    },
    '2026-09-28T10:04:00Z',
  ),
];

const source = {
  id: 's1',
  project_id: 'p1',
  name: 'Shop warehouse',
  kind: 'athena_glue',
  config: { databases: ['shop'] },
  capture: { table_count: 5, captured_at: '2026-09-23T00:00:00Z', catalog_key: 'catalog-1' },
  last_error: '',
};

// What waits for a person, when asked for: what the latest analysis saw differently
// (a metric's definition, rows to exclude, a value standing for none, whom a rule is
// about), and change sets people sent.
const withColumn = (
  tableId: string,
  name: string,
  more: Record<string, unknown>,
  snapshot: typeof showcaseSnapshot,
) => ({
  ...snapshot,
  tables: snapshot.tables.map((t) =>
    t.id !== tableId
      ? t
      : { ...t, columns: t.columns.map((c) => (c.name === name ? { ...c, ...more } : c)) },
  ),
});

export const showcaseReviewSnapshot = [
  (s: typeof showcaseSnapshot) =>
    withColumn('shop.orders', 'channel', { proposed_exclusion: 'test', excluded_rows: 48_120 }, s),
  (s: typeof showcaseSnapshot) =>
    withColumn(
      'shop.sessions',
      'device',
      { proposed_exclusion: 'bot', excluded_rows: 6_904_400 },
      s,
    ),
  (s: typeof showcaseSnapshot) =>
    withColumn(
      'shop.customers',
      'region',
      { proposed_no_value_marker: 'UNKNOWN', proposed_no_value_share: 0.043 },
      s,
    ),
  (s: typeof showcaseSnapshot) =>
    withColumn(
      'shop.returns',
      'reason',
      {
        excludes_rows_when: 'fraud',
        proposed_exclusion_scope: 'entity',
        proposed_exclusion_scope_reason: 'every return of an account closed for fraud is marked so',
      },
      s,
    ),
].reduce((s, f) => f(s), {
  ...showcaseSnapshot,
  metrics: showcaseSnapshot.metrics.map((m) =>
    m.id === 'shop.orders:revenue'
      ? {
          ...m,
          proposed: {
            ...m,
            proposed: null,
            filters: [{ column: 'channel', op: '!=', value: 'test' }],
          },
        }
      : m.id === 'shop.sessions:visitors'
        ? { ...m, proposed: { ...m, proposed: null, target_column: 'id', aggregation: 'count' } }
        : m,
  ),
} as typeof showcaseSnapshot);

const waiting = (
  id: string,
  title: string,
  author: string,
  origin: string,
  hoursAgo: number,
  changes: unknown[],
) => ({
  id,
  title,
  changes,
  status: 'pending',
  author,
  created_at: new Date(Date.UTC(2026, 8, 28, 12 - hoursAgo)).toISOString(),
  base_version: 12,
  applied_version: null,
  decided_by: null,
  origin,
});

export const showcaseChanges = [
  waiting('cs1', 'Repeat buyer', 'mina', 'conversation:c1', 2, [
    {
      kind: 'term.add',
      term: {
        term: 'Repeat buyer',
        meaning: 'A customer with two or more orders',
        refers: [{ table: 'shop.orders', column: 'customer_id', values: [] }],
        synonyms: ['returning customer'],
        source: 'conversation',
        added_by: 'mina',
        added_at: '2026-09-28T10:00:00Z',
      },
    },
  ]),
  waiting('cs2', 'Revenue as the finance team counts it', 'jun', 'document:d1', 5, [
    { kind: 'metric.update', metric: 'shop.orders:revenue', synonyms: ['sales', 'GMV'] },
    { kind: 'exclusion.set', table: 'shop.orders', column: 'channel', value: 'test' },
    { kind: 'concept.update', concept: 'customer', synonyms: ['buyer', 'member', 'account'] },
  ]),
  waiting('cs3', 'Leave test orders out', 'ara', '', 20, [
    { kind: 'exclusion.set', table: 'shop.orders', column: 'channel', value: 'test' },
  ]),
  waiting('cs4', 'VIP includes the silver tier', 'mina', 'conversation:c1', 30, [
    {
      kind: 'term.update',
      term: 'VIP',
      meaning: 'Customers of the silver, gold and platinum tiers',
    },
    { kind: 'table.update', table: 'shop.customers', description: 'One row per account' },
  ]),
  waiting('cs5', 'VIP is the gold tier alone', 'jun', 'conversation:c2', 8, [
    { kind: 'term.update', term: 'VIP', meaning: 'Customers of the gold tier alone' },
  ]),
];

const example = (id: string, question: string, engine: string, reason = '') => ({
  question_id: id,
  question,
  asked_at: '2026-09-28T09:00:00Z',
  engine,
  reason,
});

/** What the QuerySpec passed on, gathered by shape, when asked for. */
export const showcasePassedOn = {
  asked: 64,
  passed_on: 22,
  groups: [
    {
      name: 'share of a total within each group',
      kind: 'shape',
      count: 9,
      answered_by: { ontop: 6, direct: 2, '': 1 },
      examples: [
        example('p1', "What share of each channel's revenue came from VIP customers?", 'ontop'),
        example('p2', 'Share of returns by reason within each category', 'direct'),
        example(
          'p3',
          'Per region, what part of orders were repeat buyers?',
          '',
          'no path could say it',
        ),
      ],
    },
    {
      name: 'change against the same period last year',
      kind: 'shape',
      count: 6,
      answered_by: { ontop: 4, direct: 2 },
      examples: [example('p4', 'Revenue this August against last August', 'ontop')],
    },
    {
      name: 'running total over days',
      kind: 'shape',
      count: 4,
      answered_by: { direct: 4 },
      examples: [example('p5', 'Cumulative orders through September', 'direct')],
    },
    {
      name: '',
      kind: 'empty',
      count: 3,
      answered_by: { '': 3 },
      examples: [example('p6', 'Visitors from the kiosk', '', 'every figure was empty')],
    },
  ],
};

const impact = {
  base_version: 12,
  reached: [
    { kind: 'metric', id: 'shop.orders:revenue', label: 'Revenue', how: 'changed', through: '' },
    { kind: 'term', id: 'VIP', label: 'VIP', how: 'changed', through: '' },
  ],
  reached_total: 2,
  questions_read: 14,
  counts: { same: 12, changes: 2, breaks: 0, mends: 0 },
  differing: [],
  safe: true,
  // Its reading's token: an apply or promote goes on it, after the last assessment of it.
  impact_token: 'showcase-impact',
};

/**
 * One independent decision as GET /knowledge/decisions lists it
 * (knoria_api.knowledge_decisions): what the home's top three and the decision inbox show.
 */
export type ShowcaseDecision = {
  id: string;
  title: string;
  reason: string;
  members: string[];
  kind: 'proposals' | 'pending' | 'registry';
  priority: number;
};

/** A waiting change set is a decision of its own (knowledge_decisions.all_decisions). */
export const changeDecision = (change: { id: string; title: string }): ShowcaseDecision => ({
  id: `change:${change.id}`,
  title: change.title,
  reason: '프로젝트 기준에 반영하기 위해 준비한 변경입니다.',
  members: [],
  kind: 'pending',
  priority: 2,
});

/** A metric whose proposed calculation differs from the one in use (snapshot_decisions). */
export const metricDecision = (metric: {
  id: string;
  label: string;
  table: string;
}): ShowcaseDecision => ({
  id: `metric:${metric.id}`,
  title: `${metric.label}: 계산 기준`,
  reason: '기존 지표와 제안된 계산 정의가 다릅니다.',
  members: [metric.table],
  kind: 'proposals',
  priority: 2,
});

/**
 * What core.knowledge.registration.snapshot_decisions finds in showcaseReviewSnapshot:
 * the two exclusions, the exclusion scope and the two changed metrics. The `UNKNOWN`
 * marker seen in shop.customers.region is an observation and asks no one.
 */
export const showcaseReviewDecisions: ShowcaseDecision[] = [
  {
    id: 'exclusion:shop.orders.channel',
    title: 'Channel: 집계에서 제외할 값',
    reason: '값의 관측과 행 제외는 다릅니다. 제외하면 계산 대상이 바뀝니다.',
    members: ['shop.orders.channel'],
    kind: 'proposals',
    priority: 2,
  },
  {
    id: 'exclusion:shop.sessions.device',
    title: 'Device: 집계에서 제외할 값',
    reason: '값의 관측과 행 제외는 다릅니다. 제외하면 계산 대상이 바뀝니다.',
    members: ['shop.sessions.device'],
    kind: 'proposals',
    priority: 2,
  },
  {
    id: 'exclusion_scope:shop.returns.reason',
    title: 'Reason: 제외할 범위',
    reason: '현재 행만 제외할지 연결된 개체의 자료도 제외할지에 따라 계산이 달라집니다.',
    members: ['shop.returns.reason'],
    kind: 'proposals',
    priority: 2,
  },
  metricDecision({ id: 'shop.orders:revenue', label: 'Revenue', table: 'shop.orders' }),
  metricDecision({ id: 'shop.sessions:visitors', label: 'Visitors', table: 'shop.sessions' }),
];

/**
 * The project's decisions answered as the API answers them: in (priority, id) order,
 * three to the home unless asked for more, one when a target is named, and no team
 * state stored. A later call replaces an earlier one's answer.
 */
export async function routeDecisions(page: Page, projectId: string, given: ShowcaseDecision[]) {
  const items = [...given]
    .sort((a, b) => a.priority - b.priority || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0))
    .map((item) => ({
      ...item,
      impact: 'unknown',
      basis: '0'.repeat(64),
      state: 'open',
      assignee: '',
      state_revision: 0,
      defer_reason: '',
    }));
  await page.route(`**/api/projects/${projectId}/knowledge/decisions**`, (route) => {
    const url = new URL(route.request().url());
    // Every decision under each of its names, none with a team state stored.
    if (url.pathname.endsWith('/states'))
      return route.fulfill({
        json: {
          states: Object.fromEntries(
            items.map((item) => [item.id, { state: 'open', revision: 0 }]),
          ),
        },
      });
    if (!url.pathname.endsWith('/decisions')) return route.fallback();
    const offset = Number(url.searchParams.get('offset') ?? 0);
    const limit = Number(url.searchParams.get('limit') ?? 3);
    const target = url.searchParams.get('target') ?? '';
    const listed = target ? items.filter((item) => item.id === target) : items;
    return route.fulfill({
      json: {
        items: listed.slice(offset, offset + limit),
        total: listed.length,
        all_total: items.length,
        deferred: 0,
        next: offset + limit < listed.length ? offset + limit : null,
        budget_exceeded: listed.length > 5,
        canonical_version: 12,
      },
    });
  });
}

/**
 * Agent chat switched on as a deployment switches it: config.json's `agentChat` and the
 * API's question options both come from KNORIA_AGENT_CHAT, and the page follows the
 * API's per-project answer. The API under test runs with it off, so both are answered.
 */
export async function agentChatOn(page: Page, projectId: string) {
  await page.route('**/config.json', (route) =>
    route.fulfill({ json: { auth: 'dev', agentChat: true, answererRuntimeArn: 'test-runtime' } }),
  );
  // Read once, before the page asks: a read begun as a test ends would outlive it and fail it.
  const path = `/api/projects/${projectId}/chat/question-options`;
  const response = await page.request.get(path);
  if (!response.ok()) throw new Error(`No question options: ${response.status()}`);
  const options = await response.json();
  await page.route(`**${path}`, (route) =>
    route.fulfill({ json: { ...options, agent_chat: true } }),
  );
}

/** Every read of one project answered from the made-up shop, so its page draws in full. */
/**
 * A route's answer of the knowledge as /knowledge/pages gives one that fits in a page
 * (inline): `fulfill`'s options with `json` the knowledge (knoria_api.knowledge KnowledgePage).
 */
export const knowledgePage = (options: { json: unknown }) => ({
  json: {
    kind: 'knowledge',
    revision: 'r1',
    total_bytes: JSON.stringify(options.json).length,
    offset: 0,
    next_offset: null,
    encoding: 'json',
    data: options.json,
  },
});

/** `tables`: more of them in the project's knowledge, for a test that asks about its own. */
export async function showcase(
  page: Page,
  projectId: string,
  { review = false, tables: more = [] as typeof tables } = {},
) {
  const json = (data: unknown) => ({ json: data });
  const at = (path: string) => `**/api/projects/${projectId}${path}`;
  const known = review ? showcaseReviewSnapshot : showcaseSnapshot;
  const snapshot = { ...known, tables: [...known.tables, ...more] };
  await page.route(at('/knowledge/pages'), (r) =>
    r.fulfill(knowledgePage(json({ version: versions[0], snapshot }))),
  );
  await page.route(at('/knowledge/versions'), (r) => r.fulfill(json({ versions })));
  await page.route(at('/knowledge/changes**'), (r) =>
    r.request().method() === 'GET'
      ? r.fulfill(json({ changes: review ? showcaseChanges : [] }))
      : r.fallback(),
  );
  await page.route(at('/knowledge/impact'), (r) => r.fulfill(json(impact)));
  // No assessment ran on the reading (evaluationsApi.latest).
  await page.route(at('/evaluations/latest**'), (r) => r.fulfill(json(null)));
  await page.route(at('/knowledge/recent**'), (r) => r.fulfill(json({ since: 11, reached: [] })));
  await page.route(at('/sources'), (r) =>
    r.request().method() === 'GET' ? r.fulfill(json({ sources: [source] })) : r.fallback(),
  );
  await page.route(at('/sources/s1'), (r) => r.fulfill(json(source)));
  await page.route(at('/sources/s1/catalog'), (r) =>
    r.fulfill(
      json({
        captured_at: '2026-09-23T00:00:00Z',
        databases: ['shop'],
        tables: tables.map((t) => ({
          database: t.database,
          name: t.name,
          description: '',
          table_type: 'EXTERNAL_TABLE',
          location: '',
          columns: t.columns
            .filter((c) => !c.partition_key)
            .map((c) => ({ name: c.name, type: c.type, description: '' })),
          partition_keys: t.columns
            .filter((c) => c.partition_key)
            .map((c) => ({ name: c.name, type: c.type, description: '' })),
        })),
      }),
    ),
  );
  await page.route(at('/sources/s1/analyses'), (r) => r.fulfill(json({ analyses: [] })));
  await page.route(at('/chat/conversations'), (r) =>
    r.fulfill(
      json({
        conversations: [
          {
            id: 'c1',
            title: showcaseQuestions[0].question,
            created_at: '',
            updated_at: '2026-09-28T10:04:00Z',
          },
        ],
      }),
    ),
  );
  await page.route(at('/chat/conversations/c1/questions'), (r) =>
    r.fulfill(json({ questions: showcaseQuestions })),
  );
  await page.route(at('/fallthroughs**'), (r) =>
    r.fulfill(json(review ? showcasePassedOn : { asked: 0, passed_on: 0, groups: [] })),
  );
  await routeDecisions(
    page,
    projectId,
    review ? [...showcaseChanges.map(changeDecision), ...showcaseReviewDecisions] : [],
  );
}
