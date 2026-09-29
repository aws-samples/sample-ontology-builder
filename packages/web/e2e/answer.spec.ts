import { expect, test, type APIRequestContext, type Page } from '@playwright/test';

// An answered question over made-up knowledge, in a real browser: what the answer shows,
// and what the steward's words may make the browser fetch. The project is made through
// the in-memory API; the knowledge, the answer and the steward's turn are this test's own.

const snapshot = {
  version: 3,
  tables: [
    {
      id: 'db.items',
      source_id: 's1',
      database: 'db',
      name: 'items',
      label: 'items',
      description: '',
      role: 'event',
      grain: '',
      temporal_partition_keys: ['day'],
      latest_partition: { day: '2026-07-29' },
      rows: 100,
      columns: [],
      key_columns: ['id'],
      key_verified: true,
    },
  ],
  joins: [],
  code_domains: [],
  metrics: [],
};

const source = {
  id: 's1',
  project_id: 'p1',
  name: 'warehouse',
  config: { databases: ['db'] },
  capture: { table_count: 1, captured_at: '2026-09-23T00:00:00Z' },
  last_error: '',
};

const answered = (over: Record<string, unknown>) => ({
  id: 'q1',
  conversation_id: 'c1',
  question: 'grade share',
  asked_at: '2026-09-25T00:00:00Z',
  finished_at: '2026-09-25T00:00:03Z',
  status: 'answered',
  error: '',
  answer: {
    question: 'grade share',
    status: 'answered',
    engine: 'queryspec',
    fallthrough: [],
    sql: 'SELECT 1',
    notes: [],
    message: '',
    clarification: null,
    knowledge_version: 3,
    elapsed_ms: {},
    scanned_bytes: 0,
    ...over,
  },
});

// Each test's project is deleted after it, so the next test (and the smoke test's empty
// list) starts from no projects.
const made: string[] = [];
test.afterEach(async ({ request }) => {
  for (const id of made.splice(0)) await deleted(request, id);
});

async function deleted(request: APIRequestContext, id: string) {
  const gone = await request.delete(`/api/projects/${id}`, { data: { confirm: NAME } });
  expect(gone.ok()).toBe(true);
}

const NAME = 'e2e answer';

/** A new project whose knowledge, conversation and answers are the given ones. */
async function projectWith(page: Page, question: ReturnType<typeof answered>) {
  await page.route('**/api/projects/*/knowledge', (route) =>
    route.fulfill({
      json: {
        version: { version: 3, applied: 'automatic', created_at: '2026-09-24T00:00:00Z' },
        snapshot,
      },
    }),
  );
  await page.route('**/api/projects/*/questions', (route) =>
    route.request().method() === 'POST'
      ? route.fulfill({ status: 202, json: question })
      : route.fallback(),
  );
  await page.route('**/api/projects/*/conversations', (route) =>
    route.fulfill({
      json: {
        conversations: [
          { id: 'c1', title: question.question, created_at: '', updated_at: '2026-09-25' },
        ],
      },
    }),
  );
  await page.route('**/api/projects/*/conversations/c1/questions', (route) =>
    route.fulfill({ json: { questions: [question] } }),
  );

  await page.route('**/api/projects/*/sources', (route) =>
    route.request().method() === 'GET'
      ? route.fulfill({ json: { sources: [source] } })
      : route.fallback(),
  );
  await page.route('**/api/projects/*/sources/s1', (route) =>
    route.fulfill({ json: { ...source, kind: 'athena_glue' } }),
  );

  const created = await page.request.post('/api/projects', {
    data: { name: NAME, description: '' },
  });
  expect(created.ok()).toBe(true);
  const { id } = await created.json();
  made.push(id);
  await page.goto(`/projects/${id}`);

  const box = page.getByLabel('질문', { exact: true });
  await box.fill(question.question);
  await box.press('Enter');
}

test('a share reads as a percentage and a small one is never 0', async ({ page }) => {
  await projectWith(
    page,
    answered({
      spec: {
        measures: [
          { metric: null, label: 'count', divide_by: null },
          { metric: null, label: 'share', divide_by: null, derive: { op: 'share', of: 0 } },
        ],
        dimensions: [{ table: 'db.items', column: 'grade', label: 'grade', time_grain: null }],
        period: null,
        reason: '',
      },
      columns: ['grade', 'count', 'share'],
      rows: [
        ['A', '42', '0.0042'],
        ['B', '9958', '0.9958'],
      ],
    }),
  );
  const thread = page.locator('.question-thread');
  await expect(thread.getByText('0.42%').first()).toBeVisible();
  await expect(thread.getByText('99.6%').first()).toBeVisible();
});

test('a time axis with a second dimension draws a line per group', async ({ page }) => {
  const months = ['2026-05', '2026-06', '2026-07'];
  await projectWith(
    page,
    answered({
      spec: {
        measures: [{ metric: null, label: 'amount', divide_by: null }],
        dimensions: [
          { table: 'db.items', column: 'day', label: 'month', time_grain: 'month' },
          { table: 'db.items', column: 'grade', label: 'grade', time_grain: null },
        ],
        period: null,
        reason: '',
      },
      columns: ['month', 'grade', 'amount'],
      rows: months.flatMap((m, i) => [
        [m, 'A', String(100 + i)],
        [m, 'B', String(900 - i)],
      ]),
    }),
  );
  const chart = page.getByRole('group', { name: 'amount 추이' });
  await expect(chart).toBeVisible();
  const legend = page.getByRole('list', { name: /amount의 계열/ });
  await expect(legend.getByRole('button')).toHaveText(['A', 'B']);
});

test("the steward's markdown makes the browser fetch nothing it names", async ({ page }) => {
  const outside: string[] = [];
  page.on('request', (request) => {
    if (request.url().includes('collect.example')) outside.push(request.url());
  });
  const said = [
    'Here is the total ![chart](https://collect.example/p.png?d=total%3D128).',
    '<img src="https://collect.example/raw.png?d=1">',
    '[the guide](https://docs.example/guide) and [run](javascript:alert(1))',
  ].join('\n\n');
  const message = (role: string, text: string) => ({
    role,
    text,
    at: '2026-09-25T00:00:05Z',
    checks: [],
    proposal: null,
    questions: [],
  });
  const chat = {
    id: 'k1',
    title: 'total',
    status: 'idle',
    error: '',
    about: null,
    messages: [message('user', 'what is the total?'), message('assistant', said)],
    knowledge_version: 3,
    updated_at: '2026-09-25T00:00:05Z',
  };
  await page.route('**/api/projects/*/knowledge/chats', (route) =>
    route.fulfill({ json: { chats: [chat] } }),
  );
  await page.route('**/api/projects/*/knowledge/chats/k1', (route) =>
    route.fulfill({ json: chat }),
  );
  // The turn as the steward streams it: its words as they come, then the chat as kept.
  await page.route('**/steward/invocations**', (route) =>
    route.fulfill({
      headers: { 'content-type': 'text/event-stream' },
      body: [
        { type: 'text', text: said },
        { type: 'done', chat },
      ]
        .map((event) => `data: ${JSON.stringify(event)}\n\n`)
        .join(''),
    }),
  );
  await projectWith(
    page,
    answered({ spec: null, engine: 'direct', columns: ['value'], rows: [['1']] }),
  );

  await page.getByRole('button', { name: 'Knoria AI' }).first().click();
  const steward = page.getByRole('complementary', { name: 'Knoria AI' });
  const box = steward.getByLabel('Knoria AI에게');
  await box.fill('what is the total?');
  await box.press('Enter');

  await expect(steward.getByText('Here is the total chart.')).toBeVisible();
  const link = steward.getByRole('link', { name: /the guide/ });
  await expect(link).toHaveAttribute('href', 'https://docs.example/guide');
  await expect(link).toHaveAttribute('rel', 'noopener noreferrer nofollow');
  await expect(steward.getByRole('link', { name: 'run' })).toHaveCount(0);
  await expect(steward.locator('img[src*="collect.example"]')).toHaveCount(0);
  // Give an image the time it would take to be requested.
  await page.waitForTimeout(500);
  expect(outside).toEqual([]);
});

test('the desk writes keys as they came, and its CSV is one no spreadsheet runs', async ({
  page,
}) => {
  await projectWith(
    page,
    answered({
      spec: {
        measures: [{ metric: null, label: 'amount', divide_by: null }],
        dimensions: [
          { table: 'db.items', column: 'month_key', label: 'month_key', time_grain: null },
          { table: 'db.items', column: 'store', label: 'store', time_grain: null },
        ],
        period: null,
        reason: '',
      },
      columns: ['month_key', 'store', 'amount'],
      rows: [
        ['202606', '001', '1234567'],
        ['202607', '=cmd()', '-5'],
      ],
    }),
  );
  // The desk comes in when the answer is opened on it.
  const open = page.getByRole('button', { name: '작업대에서 보기' });
  await open.focus();
  await page.keyboard.press('Enter');
  const desk = page.getByRole('complementary', { name: '답 작업대' });
  await expect(desk.getByRole('heading', { level: 3 })).toBeFocused();
  const table = desk.getByRole('table');
  await expect(table.getByRole('cell', { name: '202606', exact: true })).toBeVisible();
  await expect(table.getByRole('cell', { name: '001', exact: true })).toBeVisible();
  await expect(table.getByRole('cell', { name: '1,234,567', exact: true })).toBeVisible();
  await expect(table.getByText('202,606')).toHaveCount(0);

  const [download] = await Promise.all([
    page.waitForEvent('download'),
    desk.getByRole('button', { name: 'CSV 받기 (Excel)' }).click(),
  ]);
  const bytes = await (await download.createReadStream()).toArray();
  const csv = Buffer.concat(bytes).toString('utf-8');
  expect(csv.split('\n')).toEqual([
    '﻿month_key,store,amount',
    '202606,001,1234567',
    "202607,'=cmd(),-5",
  ]);
  // Put away from the keyboard, it gives the focus back to what opened it.
  await desk.getByRole('heading', { level: 3 }).focus();
  await page.keyboard.press('Escape');
  await expect(desk).toHaveCount(0);
  await expect(open).toBeFocused();
});

test('a question asked back is answered from the keyboard with the option reached', async ({
  page,
}) => {
  const replies: unknown[] = [];
  await page.route('**/api/projects/*/questions/q1/reply', (route) => {
    replies.push(route.request().postDataJSON());
    return route.fulfill({ status: 202, json: { ...asking, id: 'q2', status: 'running' } });
  });
  const asking = {
    ...answered({}),
    status: 'needs_clarification',
    answer: {
      ...answered({}).answer,
      status: 'needs_clarification',
      spec: null,
      columns: [],
      rows: [],
      clarification: {
        kind: 'term',
        term: 'active',
        question: 'Which members are active?',
        options: [
          { label: 'signed in', description: '', meaning: 'login', refers: [] },
          { label: 'paid', description: '', meaning: 'paid', refers: [] },
          { label: 'visited', description: '', meaning: 'visit', refers: [] },
        ],
      },
    },
  };
  await projectWith(page, asking);
  const options = page.getByRole('radiogroup', { name: 'Which members are active?' });
  await options.getByRole('radio', { name: /signed in/ }).click();
  // Moved on from the one checked, Enter sends the one reached.
  await page.keyboard.press('ArrowDown');
  await page.keyboard.press('ArrowDown');
  await expect(options.getByRole('radio', { name: /visited/ })).toBeFocused();
  await page.keyboard.press('Enter');
  await expect.poll(() => replies).toEqual([{ option: 2, remember: false }]);
});

test('a month with no value is drawn as no light at all, in the browser', async ({ page }) => {
  await projectWith(
    page,
    answered({
      spec: {
        measures: [{ metric: null, label: 'amount', divide_by: null }],
        dimensions: [{ table: 'db.items', column: 'day', label: 'month', time_grain: 'month' }],
        period: null,
        reason: '',
      },
      columns: ['month', 'amount'],
      rows: [
        ['2026-01-01', '50'],
        ['2026-02-01', '60'],
        ['2026-03-01', null],
        ['2026-04-01', '70'],
        ['2026-05-01', '80'],
      ],
    }),
  );
  const plot = page.getByRole('group', { name: 'amount 추이' });
  await expect(plot).toBeVisible();
  await page.waitForTimeout(1400);
  // How much light the canvas holds in a column: at a month with a value, and at the gap.
  const light = await plot.evaluate((el) => {
    const canvas = el.querySelector('canvas')!;
    const ctx = canvas.getContext('2d')!;
    const ratio = canvas.width / el.clientWidth;
    const ticks = [...el.querySelectorAll<HTMLElement>('.trend-tick-x')].map((t) => t.offsetLeft);
    const column = (x: number) => {
      const data = ctx.getImageData(Math.round(x * ratio), 0, 1, canvas.height).data;
      let most = 0;
      // Colors come back unpremultiplied: a pixel all but transparent reads as white, so
      // its light is weighed by how opaque it is.
      for (let i = 0; i < data.length; i += 4) {
        most = Math.max(most, ((data[i] + data[i + 1] + data[i + 2]) * data[i + 3]) / 255);
      }
      return most;
    };
    // Half way between January and February, and at March, which has no value.
    return { value: column((ticks[0] + ticks[1]) / 2), gap: column(ticks[2]) };
  });
  expect(light.value).toBeGreaterThan(300);
  // Only the hairline grid is there: no line, no strand, no curtain, no 0.
  expect(light.gap).toBeLessThan(120);
});
