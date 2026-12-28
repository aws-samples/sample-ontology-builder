import { answerExplorer } from './conversation-navigation';
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import { knowledgePage } from './showcase';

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
async function projectWith(
  page: Page,
  question: ReturnType<typeof answered>,
  language: 'ko' | 'en' = 'ko',
) {
  await page.route('**/api/projects/*/knowledge/pages', (route) =>
    route.fulfill(
      knowledgePage({
        json: {
          version: { version: 3, applied: 'automatic', created_at: '2026-09-24T00:00:00Z' },
          snapshot,
        },
      }),
    ),
  );
  await page.route('**/api/projects/*/chat/questions', (route) =>
    route.request().method() === 'POST'
      ? route.fulfill({ status: 202, json: question })
      : route.fallback(),
  );
  await page.route('**/api/projects/*/chat/conversations', (route) =>
    route.fulfill({
      json: {
        conversations: [
          { id: 'c1', title: question.question, created_at: '', updated_at: '2026-09-25' },
        ],
      },
    }),
  );
  await page.route('**/api/projects/*/chat/conversations/c1/questions', (route) =>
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
  await page.addInitScript((lang) => localStorage.setItem('knoria.language', lang), language);
  await page.goto(`/projects/${id}`);

  const box = page.getByLabel(language === 'en' ? 'Question' : '질문', { exact: true });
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

test("a steward's proposal the engine refuses says why, and stays to be applied", async ({
  page,
}) => {
  const added = {
    kind: 'metric.add',
    table: 'db.items',
    name: 'paid',
    definition: { label: 'paid', aggregation: 'count' },
  };
  const message = (role: string, text: string, proposal: unknown = null) => ({
    role,
    text,
    at: '2026-09-25T00:00:05Z',
    checks: [],
    proposal,
    questions: [],
  });
  const chat = {
    id: 'k1',
    title: 'paid',
    status: 'idle',
    error: '',
    about: null,
    messages: [
      message('user', 'add paid'),
      message('assistant', 'Here is the metric.', {
        summary: 'paid',
        changes: [added],
        applies: [],
        replaces: [],
        decided: null,
        change_id: null,
        applied_version: null,
      }),
    ],
    knowledge_version: 3,
    updated_at: '2026-09-25T00:00:05Z',
  };
  await page.route('**/api/projects/*/knowledge/chats', (route) =>
    route.fulfill({ json: { chats: [chat] } }),
  );
  await page.route('**/api/projects/*/knowledge/chats/k1', (route) =>
    route.fulfill({ json: chat }),
  );
  let impactBlocked = true;
  await page.route('**/api/projects/*/knowledge/impact', (route) =>
    impactBlocked
      ? route.fulfill({ status: 422, json: { detail: 'Could not calculate the proposal impact.' } })
      : route.fulfill({
          json: {
            base_version: 3,
            reached: [],
            reached_total: 0,
            questions_read: 0,
            counts: {},
            differing: [],
            safe: true,
            impact_token: 't',
          },
        }),
  );
  await page.route('**/steward/invocations**', (route) =>
    route.fulfill({
      headers: { 'content-type': 'text/event-stream' },
      body: `data: ${JSON.stringify({ type: 'done', chat })}\n\n`,
    }),
  );
  // The apply, refused as the API refuses a metric that does not compute on the source.
  await page.route('**/api/projects/*/knowledge/chats/k1/messages/1/apply', (route) =>
    route.fulfill({
      status: 422,
      json: {
        detail: {
          code: 'knowledge.edit_invalid',
          message: 'as the server put it',
          metrics: { 'db.items.paid': ["state에 없는 값 'paid'"] },
        },
      },
    }),
  );
  await projectWith(
    page,
    answered({ spec: null, engine: 'direct', columns: ['value'], rows: [['1']] }),
    'en',
  );

  await page.getByRole('button', { name: 'Knoria AI' }).first().click();
  const steward = page.getByRole('complementary', { name: 'Knoria AI' });
  const box = steward.getByLabel('To Knoria AI');
  await box.fill('add paid');
  await box.press('Enter');
  const apply = steward.getByRole('button', { name: 'Apply (v4)' });
  await expect(steward.getByRole('alert')).toContainText(
    'Could not calculate the proposal impact.',
  );
  await expect(apply).toBeDisabled();
  // A narrow dock wraps whole proposal actions; their labels stay on a single line.
  const viewport = page.viewportSize()!;
  await page.setViewportSize({ width: 360, height: 760 });
  const actions = steward.locator('.steward-proposal-actions');
  await expect(actions.getByRole('button', { name: 'Send for review' })).toBeVisible();
  for (const button of await actions.getByRole('button').all()) {
    const lines = await button.evaluate((el) => {
      const text = [...el.childNodes].find((n) => n.nodeType === Node.TEXT_NODE);
      if (!text) return 0;
      const range = document.createRange();
      range.selectNodeContents(text);
      return range.getClientRects().length;
    });
    expect(lines, await button.textContent()).toBe(1);
  }
  expect(await actions.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
  await page.setViewportSize(viewport);
  impactBlocked = false;
  await steward.getByRole('button', { name: 'Check impact again' }).click();
  // No past answer to compare with, and it says so before asking to go ahead.
  await expect(steward).toContainText('There are no confirmed past answers to compare.');
  await steward
    .getByRole('checkbox', { name: 'Apply this change without comparing past answers.' })
    .check();
  await expect(apply).toBeEnabled();
  await apply.click();
  await expect(steward.getByRole('alert')).toHaveText(
    "Not applied: some metrics do not compute on the source. db.items.paid: state에 없는 값 'paid'",
  );
  // Not decided: the proposal is still there to apply once its metric computes.
  await expect(apply).toBeEnabled();
  await expect(steward.getByText('Applied as knowledge v4')).toHaveCount(0);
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
  // The explorer opens beside the conversation with the focus on its heading; its table
  // is a step away, from the board.
  const open = page.getByRole('button', { name: '자세히 보기' });
  await open.focus();
  await page.keyboard.press('Enter');
  const desk = answerExplorer(page);
  await expect(desk.getByRole('heading', { level: 2 })).toBeFocused();
  await desk.getByRole('button', { name: '표로 보기' }).click();
  const table = desk.getByRole('table');
  // The first cell of a row is its row's selector; it says the key as it came.
  await expect(table.getByRole('cell', { name: /^202606/ })).toHaveText('202606');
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
  await desk.getByRole('heading', { level: 2 }).focus();
  await page.keyboard.press('Escape');
  await expect(desk).toHaveCount(0);
  await expect(open).toBeFocused();
});

test('a question asked back is answered from the keyboard with the option reached', async ({
  page,
}) => {
  const replies: unknown[] = [];
  await page.route('**/api/projects/*/chat/questions/q1/reply', (route) => {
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
  await expect
    .poll(() => replies)
    .toEqual([{ option: 2, remember: false, response_language: 'ko' }]);
});

test('an answer come in is said once to a screen reader, in a page with one main', async ({
  page,
}) => {
  await projectWith(
    page,
    // Two rows: one would be said as its figure, with no table to scroll.
    answered({ spec: null, engine: 'direct', columns: ['value'], rows: [['1'], ['2']] }),
  );
  await expect(page.getByRole('main')).toHaveCount(1);
  await expect(page.locator('.question-thread')).not.toHaveAttribute('aria-live');
  await expect(page.getByRole('status').filter({ hasText: '답이 왔습니다' })).toHaveText(
    '답이 왔습니다: grade share',
  );
  // The result table, on the answer's panel, is reached by Tab and scrolled by the arrows.
  await page.getByRole('button', { name: '자세히 보기' }).first().click();
  await answerExplorer(page).getByRole('button', { name: '표로 보기' }).click();
  const table = answerExplorer(page).getByRole('region', { name: '결과 표' });
  await table.focus();
  await expect(table).toBeFocused();
  // The explorer is put away from the keyboard too.
  await page.keyboard.press('Escape');
  await expect(answerExplorer(page)).toHaveCount(0);
  // The steward, opened, has the focus where one writes to it.
  await page.getByRole('button', { name: 'Knoria AI' }).first().click();
  await expect(page.getByLabel('Knoria AI에게')).toBeFocused();
});

test('a question refused for a table outside what the member can read says so, not that it is missing', async ({
  page,
}) => {
  await projectWith(page, {
    ...answered({}),
    status: 'failed',
    error: '[source.out_of_scope] TABLE_NOT_FOUND: Table awsdatacatalog.db.items does not exist',
    answer: null,
  } as unknown as ReturnType<typeof answered>);
  const problem = page.locator('.answer-problem');
  await expect(problem).toContainText('읽을 수 있는 범위 밖의 테이블입니다.');
  await expect(problem).not.toContainText('does not exist');
  await expect(problem).not.toContainText('[source.out_of_scope]');
});

test('a failed question that kept what it spent still reads as a failure, with no result', async ({
  page,
}) => {
  // Its spend is kept beside its error (spent), never as an answer.
  await projectWith(page, {
    ...answered({}),
    status: 'failed',
    error: 'synthetic failure',
    answer: null,
    spent: { tokens: { input: 10, output: 5 }, billed_bytes: 500 },
  } as unknown as ReturnType<typeof answered>);
  await expect(page.locator('.answer-problem')).toBeVisible();
  await expect(page.locator('.answer-table-wrap')).toHaveCount(0);
  await expect(page.getByRole('region', { name: '결과 표' })).toHaveCount(0);
});

test('while a question runs only it is read again, and its answer comes in through that read', async ({
  page,
}) => {
  const done = answered({ spec: null, engine: 'direct', columns: ['value'], rows: [['42']] });
  const running = { ...done, status: 'running', step: 'query', answer: null };
  let questionReads = 0;
  const conversationReads: number[] = [];
  page.on('request', (request) => {
    if (request.url().endsWith('/conversations/c1/questions')) conversationReads.push(Date.now());
  });
  await page.route('**/api/projects/*/chat/questions/q1', (route) => {
    questionReads += 1;
    return route.fulfill({ json: questionReads < 2 ? running : done });
  });
  await projectWith(page, running as unknown as ReturnType<typeof answered>);
  await expect(page.getByText('42', { exact: true }).first()).toBeVisible({
    timeout: 10_000,
  });
  expect(questionReads).toBeGreaterThanOrEqual(2);
  // The conversation is read as it opens, not again every two seconds while it waits.
  expect(conversationReads.length).toBeLessThanOrEqual(2);
});

test('the knowledge graph is laid out off the page, in a worker, and drawn when it has settled', async ({
  page,
}) => {
  const workers: string[] = [];
  page.on('worker', (worker) => workers.push(worker.url()));
  await projectWith(
    page,
    answered({ spec: null, engine: 'direct', columns: ['value'], rows: [['1']] }),
  );
  // One concept the table records, so there is a graph to lay out.
  const known = {
    ...snapshot,
    concepts: [
      {
        name: 'item',
        label: 'Item',
        synonyms: [],
        identifiers: ['db.items.id'],
        bindings: [
          {
            table: 'db.items',
            columns: ['id'],
            identity: true,
            join: null,
            coverage: null,
            aligned: true,
          },
        ],
        key_size: 1,
        problems: [],
      },
    ],
  };
  await page.route('**/api/projects/*/knowledge/pages', (route) =>
    route.fulfill(
      knowledgePage({
        json: { version: { version: 3, applied: 'automatic', created_at: '' }, snapshot: known },
      }),
    ),
  );
  await page.reload();
  // The deck's glance draws once its layout has come from the worker.
  await expect(page.locator('.graph-glance[data-laid]').first()).toBeAttached();
  expect(workers.some((url) => url.includes('graph-layout.worker'))).toBe(true);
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
  // The thread keeps its newest lines in view, the table under the chart among them, and
  // a canvas off screen is not drawn (useAmbient): the chart is brought into view to be
  // drawn. Observe an actual frame rather than assuming a wall-clock wait painted it.
  await plot.scrollIntoViewIfNeeded();
  // How much light the canvas holds in a column: at a month with a value, and at the gap.
  const readLight = () =>
    plot.evaluate((el) => {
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
      // May must also be drawn: otherwise a left-to-right reveal could hide a broken gap.
      return {
        value: column((ticks[0] + ticks[1]) / 2),
        gap: column(ticks[2]),
        lastValue: column(ticks[4]),
      };
    });
  await expect
    .poll(async () => {
      await plot.scrollIntoViewIfNeeded();
      const light = await readLight();
      return {
        valueIsDrawn: light.value > 300,
        lastValueIsDrawn: light.lastValue > 300,
        // Only the hairline grid is there: no line, no strand, no curtain, no 0.
        gapIsEmpty: light.gap < 120,
      };
    })
    .toEqual({ valueIsDrawn: true, lastValueIsDrawn: true, gapIsEmpty: true });
});

test('how an answer was read opens in its own window from a button, and closing it goes back to the button', async ({
  page,
}) => {
  const note = (code: string, text: string) => ({ code, params: {}, text });
  await projectWith(
    page,
    answered({
      spec: null,
      engine: 'direct',
      columns: ['value'],
      rows: [['1']],
      notes: [
        note('from.a.newer.server', 'a note this screen does not know'),
        note('another.one', 'and another'),
      ],
    }),
  );
  const button = page.getByRole('button', { name: '해석 노트 2' });
  await expect(page.getByText('a note this screen does not know')).toHaveCount(0);
  await button.click();
  const dialog = page.getByRole('dialog', { name: '이 답을 어떻게 읽고 셌는지' });
  await expect(dialog.getByRole('listitem')).toHaveCount(2);
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  await expect(button).toBeFocused();
});

test('the notes open at their first line, what to check before the rest, and bring what they unfold into view', async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 640 });
  const note = (code: string, params: Record<string, string>, text: string) => ({
    code,
    params,
    text,
  });
  const retried = Array.from({ length: 4 }, () => note('answer.retried_compile', {}, '다시 해석'));
  await projectWith(
    page,
    answered({
      spec: null,
      engine: 'direct',
      columns: ['value'],
      rows: [['1']],
      notes: [
        note('text', { text: '결제일을 기준으로 8월을 셌습니다.' }, '결제일을 기준으로'),
        ...['매출', '주문 수', '반품 수', '방문자 수', '회원 수', '구매자 수', '객단가'].map(
          (measure) =>
            note('measure.expression', { measure, formula: '결제 금액 - 할인 금액' }, measure),
        ),
        ...retried,
        note('period.covered_until', { start: '2026-08-01', newest: '2026-08-20' }, '까지만'),
      ],
    }),
  );
  await page.getByRole('button', { name: '해석 노트 13, 확인할 점 1' }).click();
  const dialog = page.getByRole('dialog', { name: '이 답을 어떻게 읽고 셌는지' });
  const body = dialog.locator('.answer-notes-body');
  // What it unfolds takes no focus as the window opens, which would scroll past the rest.
  await expect(body).toBeFocused();
  expect(await body.evaluate((el) => el.scrollTop)).toBe(0);
  expect(await body.evaluate((el) => el.scrollHeight - el.clientHeight)).toBeGreaterThan(40);
  expect(await body.evaluate((el) => el.scrollWidth - el.clientWidth)).toBe(0);
  const first = await dialog.getByRole('listitem').first().textContent();
  expect(first).toContain('데이터가 2026-08-20까지만 있어');
  // Unfolded at the end of the window, the records come into view by themselves.
  const folded = dialog.getByText('첫 해석을 쿼리로 만들 수 없어 다시 해석했습니다.');
  await expect(folded.first()).toBeHidden();
  await dialog.getByText('처리 기록 4').click();
  await expect(folded.last()).toBeVisible();
  await expect
    .poll(() =>
      folded.last().evaluate((el) => {
        const box = el.closest('.answer-notes-body')!.getBoundingClientRect();
        return Math.round(el.getBoundingClientRect().bottom - box.bottom);
      }),
    )
    .toBeLessThanOrEqual(0);
});

test('one row of figures opens on the desk as figures, each named, with nothing to search', async ({
  page,
}) => {
  await projectWith(
    page,
    answered({
      spec: {
        measures: [
          { metric: null, label: 'revenue', divide_by: null },
          { metric: null, label: 'buyers', divide_by: null },
        ],
        dimensions: [],
        period: null,
        reason: '',
      },
      columns: ['revenue', 'buyers'],
      rows: [['93622443', '2343']],
    }),
  );
  await page.getByRole('button', { name: '자세히 보기' }).click();
  const desk = answerExplorer(page);
  await desk.getByRole('button', { name: '표로 보기' }).click();
  await expect(desk.getByRole('table')).toHaveCount(0);
  await expect(desk.getByRole('definition').first()).toContainText('93,622,443');
  await expect(desk.getByRole('term')).toHaveText(['revenue', 'buyers']);
  await expect(desk.getByLabel('값으로 찾기')).toHaveCount(0);
  await expect(desk.getByRole('button', { name: 'CSV 받기 (Excel)' })).toBeVisible();
});

test('a single device record stays compact with exact identifiers and timestamps', async ({
  page,
}, info) => {
  const columns = [
    '기기 ID',
    '기기 이름 ID',
    '고객사 ID',
    '모델명',
    '기기명',
    '등록 서비스 수',
    '상태',
    '생성 일시',
    '수정 일시',
  ];
  const values = [
    '00000001-1111-4222-8333-000000000001',
    '00000002-1111-4222-8333-000000000002',
    'customer-0007',
    'M-100',
    'Example Device',
    '1',
    'Active',
    '2025-09-25T13:26:18.643Z',
    '2026-03-12T16:27:21.558Z',
  ];
  await page.setViewportSize({ width: 1440, height: 1000 });
  await projectWith(page, answered({ spec: null, columns, rows: [values] }));
  await page.getByRole('button', { name: '자세히 보기' }).click();
  const desk = answerExplorer(page);
  await desk.getByRole('button', { name: '표로 보기' }).click();
  const record = desk.locator('.desk-record');
  await expect(record.getByRole('term')).toHaveText(columns);
  await expect(record.getByRole('definition')).toHaveText(values);
  await expect(desk.locator('.desk-figures')).toHaveCount(0);
  expect((await record.boundingBox())!.height).toBeLessThan(430);
  await expect(desk.getByRole('button', { name: 'CSV 받기 (Excel)' })).toBeInViewport({ ratio: 1 });
  await desk.screenshot({ path: info.outputPath('record-desktop.png') });
  await page.setViewportSize({ width: 390, height: 760 });
  await expect(record.getByRole('definition')).toHaveText(values);
  expect(await record.evaluate((node) => node.scrollWidth - node.clientWidth)).toBeLessThanOrEqual(
    1,
  );
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await desk.screenshot({ path: info.outputPath('record-mobile.png') });
});
