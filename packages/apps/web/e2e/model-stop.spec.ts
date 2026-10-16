import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import { knowledgePage } from './showcase';

// The model a question is answered with, picked in the composer, and a question stopped
// while it runs, in a real browser over the in-memory API. The project is the API's; the
// knowledge, the composer's options and the questions are this test's own. Set
// MODEL_STOP_SHOTS to a folder to keep screenshots of each state.

const NAME = 'e2e model and stop';
const shots = process.env.MODEL_STOP_SHOTS;
const DEFAULT_MODEL = 'global.anthropic.claude-sonnet-5-5';
const DEEP_MODEL = 'global.anthropic.claude-opus-5-5';

test.use({ viewport: { width: 1440, height: 1000 } });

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

const options = {
  models: [
    { id: DEFAULT_MODEL, label: 'Claude Sonnet 5.5', kind: 'balanced' },
    { id: DEEP_MODEL, label: 'Claude Opus 5.5', kind: 'deep' },
    {
      id: 'global.anthropic.claude-haiku-5-5',
      label: 'Claude Haiku 5.5',
      kind: 'fast',
    },
  ],
  default_model: DEFAULT_MODEL,
  stop: true,
};

const made: string[] = [];
test.afterEach(async ({ request }) => {
  for (const id of made.splice(0)) await deleted(request, id);
});

async function deleted(request: APIRequestContext, id: string) {
  const gone = await request.delete(`/api/projects/${id}`, { data: { confirm: NAME } });
  expect(gone.ok()).toBe(true);
}

/** A project whose knowledge is given; a question asked of it runs until it is stopped. */
async function project(page: Page) {
  const sent = { asked: [] as Record<string, unknown>[], cancelled: [] as string[] };
  let stored: Record<string, unknown> | null = null;
  await page.route('**/config.json', (route) => route.fulfill({ json: { auth: 'dev' } }));
  await page.route('**/api/projects/*/chat/question-options', (route) =>
    route.fulfill({ json: options }),
  );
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
    const body = route.request().postDataJSON() as Record<string, unknown>;
    sent.asked.push(body);
    stored = {
      id: 'q1',
      conversation_id: 'c1',
      question: body.question,
      asked_at: new Date().toISOString(),
      finished_at: null,
      status: 'running',
      stage: 'queryspec',
      step: 'query',
      tried: [],
      error: '',
      answer: null,
      term_answer: null,
      knowledge_added: null,
      model_id: body.model_id,
      cancel_requested: false,
    };
    return route.fulfill({ status: 202, json: stored });
  });
  await page.route('**/api/projects/*/chat/questions/q1/cancel', (route) => {
    sent.cancelled.push('q1');
    // Recorded on the question while it runs, as the API records it.
    stored = { ...stored!, cancel_requested: true };
    return route.fulfill({ json: stored });
  });
  await page.route('**/api/projects/*/chat/questions/q1', (route) =>
    route.fulfill({ json: stored }),
  );
  await page.route('**/api/projects/*/chat/conversations', (route) =>
    route.fulfill({
      json: {
        conversations: stored
          ? [{ id: 'c1', title: stored.question, created_at: '', updated_at: '2026-10-07' }]
          : [],
      },
    }),
  );
  await page.route('**/api/projects/*/chat/conversations/c1/questions', (route) =>
    route.fulfill({ json: { questions: stored ? [stored] : [] } }),
  );

  const created = await page.request.post('/api/projects', {
    data: { name: NAME, description: '' },
  });
  expect(created.ok()).toBe(true);
  const { id } = await created.json();
  made.push(id);
  await page.goto(`/projects/${id}`);
  return sent;
}

test('the model picked is sent with the question, and a running question is stopped', async ({
  page,
}) => {
  const sent = await project(page);
  const box = page.getByLabel('질문', { exact: true });
  await expect(box).toBeEnabled();
  // The page come in: nothing of it still arriving.
  await expect(page.locator('[data-arriving]')).toHaveCount(0);

  // The picker sits at the left end of the composer's row, the send button at the right;
  // nothing else is on that row (the project and its knowledge are told elsewhere).
  const composer = page.locator('form.question-composer');
  const picker = page.getByRole('button', { name: '모델: Claude Sonnet 5.5' });
  const send = page.getByRole('button', { name: '질문 보내기' });
  const row = (await composer.boundingBox())!;
  const at = (await picker.boundingBox())!;
  const sendAt = (await send.boundingBox())!;
  expect(at.x - row.x).toBeLessThan(32);
  expect(row.x + row.width - (sendAt.x + sendAt.width)).toBeLessThan(32);
  await expect(composer.locator('.composer-footer img')).toHaveCount(0);
  await expect(composer.getByText(/지식 v|배운 용어/)).toHaveCount(0);

  // The picker: the default named, the models offered each with a word on it.
  await picker.click();
  const menu = page.getByRole('menu', { name: '질문에 쓸 모델' });
  await expect(menu.getByRole('menuitemradio')).toHaveCount(3);
  // Opened upward from the left end, the list is whole on screen.
  await expect(menu).toBeInViewport({ ratio: 1 });
  await expect(menu.getByRole('menuitemradio', { name: /Claude Sonnet 5\.5 / })).toHaveAttribute(
    'aria-checked',
    'true',
  );
  if (shots)
    await page.screenshot({ path: `${shots}/1-composer-picker-open.png`, animations: 'disabled' });
  await menu.getByRole('menuitemradio', { name: /Claude Opus 5\.5/ }).click();
  await expect(menu).toBeHidden();
  await expect(page.getByRole('button', { name: '모델: Claude Opus 5.5' })).toBeVisible();

  await box.fill('item count');
  // The keyboard goes from the question to the model, then to sending.
  await box.focus();
  await page.keyboard.press('Tab');
  await expect(page.getByRole('button', { name: '모델: Claude Opus 5.5' })).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(send).toBeFocused();
  await box.press('Enter');
  await expect
    .poll(() => sent.asked)
    .toEqual([
      {
        question: 'item count',
        conversation_id: null,
        model_id: DEEP_MODEL,
        response_language: 'ko',
      },
    ]);

  // While it runs, the send button stops it.
  const stop = page.getByRole('button', { name: '답 만들기 중지' });
  await expect(stop).toBeVisible();
  const card = page.getByRole('article', { name: 'item count' });
  await expect(card).toBeVisible();
  if (shots)
    await page.screenshot({ path: `${shots}/2-running-stop-button.png`, animations: 'disabled' });
  await stop.click();
  await expect.poll(() => sent.cancelled).toEqual(['q1']);
  await expect(card.getByText('중지됨')).toBeVisible();
  await expect(stop).toBeHidden();
  await expect(page.getByRole('button', { name: '질문 보내기' })).toBeVisible();
  await expect(card.getByRole('button', { name: '다시 묻기' })).toBeVisible();
  if (shots) {
    await page.waitForTimeout(800); // the card's glass let go, the words come in
    await page.screenshot({ path: `${shots}/3-stopped-card.png`, animations: 'disabled' });
  }

  // Kept for this browser: read again, the picked model is the one named.
  await page.reload();
  await expect(page.getByRole('button', { name: '모델: Claude Opus 5.5' })).toBeVisible();
  await expect(page.getByRole('article', { name: 'item count' }).getByText('중지됨')).toBeVisible();

  // On a phone the list still opens whole, not past the screen's left edge.
  await page.setViewportSize({ width: 360, height: 780 });
  await page.getByRole('button', { name: '모델: Claude Opus 5.5' }).click();
  await expect(page.getByRole('menu', { name: '질문에 쓸 모델' })).toBeInViewport({ ratio: 1 });
});
