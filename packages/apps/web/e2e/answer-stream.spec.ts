import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import { knowledgePage } from './showcase';

// A question asked in a real browser both ways: streamed from the answerer (config.json
// naming its runtime and turning answerStream on), or asked of the API and polled (the
// flag off). The project is made through the in-memory API; the knowledge, the answerer's
// stream and the stored question are this test's own.

const NAME = 'e2e answer stream';
const ARN = 'arn:aws:bedrock-agentcore:ap-northeast-2:123456789012:runtime/knoria_answerer-x';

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

const running = {
  id: 'q1',
  conversation_id: 'c1',
  question: 'item count',
  asked_at: new Date().toISOString(),
  finished_at: null,
  status: 'running',
  stage: '',
  step: '',
  tried: [],
  error: '',
  answer: null,
  term_answer: null,
  knowledge_added: null,
};

const answered = {
  ...running,
  finished_at: new Date().toISOString(),
  status: 'answered',
  answer: {
    question: 'item count',
    status: 'answered',
    engine: 'queryspec',
    fallthrough: [],
    spec: {
      measures: [{ metric: null, label: 'count', divide_by: null }],
      dimensions: [],
      period: null,
      reason: '',
    },
    sql: 'SELECT 1',
    columns: ['count'],
    rows: [['4812']],
    notes: [],
    message: '',
    clarification: null,
    knowledge_version: 3,
    elapsed_ms: {},
    scanned_bytes: 0,
  },
};

const made: string[] = [];
test.afterEach(async ({ request }) => {
  for (const id of made.splice(0)) await deleted(request, id);
});

async function deleted(request: APIRequestContext, id: string) {
  const gone = await request.delete(`/api/projects/${id}`, { data: { confirm: NAME } });
  expect(gone.ok()).toBe(true);
}

/** A project whose knowledge is given, its one conversation holding `stored`. */
async function project(page: Page, config: Record<string, unknown>) {
  const asked = { api: 0, answerer: [] as unknown[] };
  // Read as stored: running until the answer is in, then answered.
  let stored: Record<string, unknown> | null = null;
  await page.route('**/config.json', (route) => route.fulfill({ json: config }));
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
  await page.route('**/api/projects/*/sources', (route) =>
    route.request().method() === 'GET'
      ? route.fulfill({ json: { sources: [source] } })
      : route.fallback(),
  );
  await page.route('**/api/projects/*/sources/s1', (route) =>
    route.fulfill({ json: { ...source, kind: 'athena_glue' } }),
  );
  await page.route('**/api/projects/*/chat/questions', (route) => {
    if (route.request().method() !== 'POST') return route.fallback();
    asked.api += 1;
    stored = answered;
    return route.fulfill({ status: 202, json: running });
  });
  await page.route('**/api/projects/*/chat/questions/q1', (route) =>
    route.fulfill({ json: stored ?? running }),
  );
  await page.route('**/api/projects/*/chat/conversations', (route) =>
    route.fulfill({
      json: {
        conversations: stored
          ? [{ id: 'c1', title: 'item count', created_at: '', updated_at: '2026-10-07' }]
          : [],
      },
    }),
  );
  await page.route('**/api/projects/*/chat/conversations/c1/questions', (route) =>
    route.fulfill({ json: { questions: stored ? [stored] : [] } }),
  );
  // The answerer's stream as AgentCore sends it: taken, a step, the answer, the end.
  await page.route('**/answerer/**', (route) => {
    asked.answerer.push({
      url: route.request().url(),
      body: route.request().postDataJSON(),
      session: route.request().headers()['x-amzn-bedrock-agentcore-runtime-session-id'],
    });
    stored = answered;
    const events = [
      { type: 'accepted', question_id: 'q1', question: running },
      { type: 'stage', stage: 'queryspec', step: 'query', tried: [] },
      { type: 'answer', question_id: 'q1', answer: answered.answer, question: answered },
      { type: 'done', question_id: 'q1' },
    ];
    return route.fulfill({
      headers: { 'content-type': 'text/event-stream' },
      body: events.map((e) => `data: ${JSON.stringify(e)}\n\n`).join(''),
    });
  });

  const created = await page.request.post('/api/projects', {
    data: { name: NAME, description: '' },
  });
  expect(created.ok()).toBe(true);
  const { id } = await created.json();
  made.push(id);
  await page.goto(`/projects/${id}`);
  const box = page.getByLabel('질문', { exact: true });
  await box.fill('item count');
  await box.press('Enter');
  return asked;
}

test('with answerStream on, a question is streamed from the answerer and never posted', async ({
  page,
}) => {
  const asked = await project(page, { auth: 'dev', answererRuntimeArn: ARN, answerStream: true });
  await expect(page.locator('.question-thread').getByText('4,812').first()).toBeVisible();
  expect(asked.api).toBe(0);
  expect(asked.answerer).toEqual([
    {
      url: expect.stringContaining(
        `/answerer/runtimes/${encodeURIComponent(ARN)}/invocations?qualifier=DEFAULT`,
      ),
      body: {
        project_id: expect.any(String),
        question: 'item count',
        conversation_id: null,
        // The model picked in the composer: none picked, the API's default.
        model_id: 'global.anthropic.claude-sonnet-5-5',
        // The screen's language, sent with every question (docs/engineering/agents.md).
        response_language: 'ko',
      },
      session: expect.stringMatching(/^knoria-answerer-/),
    },
  ]);
});

test('with the answerer named but answerStream off, a question is posted and polled', async ({
  page,
}) => {
  const asked = await project(page, { auth: 'dev', answererRuntimeArn: ARN });
  await expect(page.locator('.question-thread').getByText('4,812').first()).toBeVisible();
  expect(asked.api).toBe(1);
  expect(asked.answerer).toEqual([]);
});
