import { expect, test } from '@playwright/test';
import { agentChatOn, showcase } from './showcase';

// What a person gets when they copy an answer, read back from a real clipboard: a page of a
// mail and the lines of a messenger. The answer is this test's own, and hostile on purpose.

const NAME = 'e2e answer copy';
const made: string[] = [];
test.use({ permissions: ['clipboard-read', 'clipboard-write'] });
test.afterEach(async ({ request }) => {
  for (const id of made.splice(0))
    await request.delete(`/api/projects/${id}`, { data: { confirm: NAME } });
});

const asked_at = '2026-09-28T10:00:00Z';
const finished_at = '2026-09-28T10:00:24Z';
const shared = { conversation_id: 'c1', asked_at, finished_at, error: '', term_answer: null };
const answer = {
  engine: 'queryspec',
  fallthrough: [],
  notes: [],
  message: '',
  clarification: null,
  knowledge_version: 3,
  elapsed_ms: {},
  scanned_bytes: 0,
};
const reply = {
  ...shared,
  id: 'turn-1',
  question: '8월 매장별 매출',
  status: 'chat',
  knowledge_added: null,
  parts: ['result-1'],
  answer: {
    ...answer,
    question: '8월 매장별 매출',
    status: 'chat',
    spec: null,
    sql: '',
    columns: [],
    rows: [],
    message: '**성수 본점**의 매출이 가장 높습니다.\n\n- 반품은 뺐습니다.',
  },
};
const result = {
  ...shared,
  id: 'result-1',
  agent_turn_id: 'turn-1',
  question: '8월 매장별 매출',
  status: 'answered',
  knowledge_added: null,
  answer: {
    ...answer,
    question: '8월 매장별 매출',
    status: 'answered',
    sql: 'SELECT 1',
    spec: {
      measures: [
        { metric: null, label: '매출', divide_by: null },
        { metric: null, label: '증감률', divide_by: null },
      ],
      dimensions: [{ table: 'db.shops', column: 'shop', label: '매장', time_grain: null }],
      period: { start: '2026-08-01', end: '2026-08-31' },
      reason: '',
    },
    columns: ['매장', '매출', '증감률'],
    column_types: ['varchar', 'bigint', 'double'],
    column_readings: ['', 'number', 'percent'],
    rows: [
      ['성수 본점', '184203100', '0.0703'],
      ['<script>alert(1)</script>\t001', '-61500000', null],
    ],
  },
};
const turn = {
  id: 'turn-1',
  conversation_id: 'c1',
  status: 'completed',
  cancel_requested: false,
  created_at: asked_at,
  finished_at,
  model_id: 'claude',
  calls: [{ id: 'call-1', name: 'ask', status: 'completed', elapsed_ms: 900 }],
  question_ids: ['result-1'],
  model_calls: 2,
  input_tokens: 0,
  output_tokens: 0,
  model_usd: 0,
  withheld: '',
  revision: 2,
};

test('an answer is copied as cells for a mail or a sheet and as lines for a message', async ({
  page,
}) => {
  const created = await page.request.post('/api/projects', {
    data: { name: NAME, description: '' },
  });
  const { id } = await created.json();
  made.push(id);
  await showcase(page, id);
  await agentChatOn(page, id);
  const at = (path: string) => `**/api/projects/${id}/chat/conversations${path}`;
  await page.route(at(''), (route) =>
    route.fulfill({
      json: {
        conversations: [
          { id: 'c1', title: reply.question, created_at: asked_at, updated_at: finished_at },
        ],
      },
    }),
  );
  await page.route(at('/c1/questions'), (route) =>
    route.fulfill({ json: { questions: [reply, result] } }),
  );
  await page.route(at('/c1/turns'), (route) => route.fulfill({ json: { turns: [turn] } }));
  await page.goto(`/projects/${id}?conversation=c1`);

  const button = page.getByRole('button', { name: '답변 복사' });
  await expect(button).toBeInViewport({ ratio: 1 });
  // Both read in one go: what stands above them may still be settling.
  const row = () =>
    page.locator('.current-stage-row').evaluate((row) => {
      const box = (selector: string) => row.querySelector(selector)!.getBoundingClientRect();
      const [copy, settled] = [box('.answer-copy button'), box('.current-stage-settled')];
      return {
        height: copy.height,
        middles: copy.y + copy.height / 2 - (settled.y + settled.height / 2),
        between: settled.x - (copy.x + copy.width),
        settled: settled.x,
      };
    });
  // One quiet row under the answer: the same line, the copy first.
  const before = await row();
  expect(before.height).toBeGreaterThanOrEqual(24);
  expect(Math.abs(before.middles)).toBeLessThan(1);
  expect(before.between).toBeGreaterThan(0);

  await button.click();
  await expect(page.getByRole('button', { name: '복사했습니다' })).toBeVisible();
  // Saying so moves nothing beside it.
  expect((await row()).settled).toBe(before.settled);

  const copied = await page.evaluate(async () => {
    const [item] = await navigator.clipboard.read();
    const read = async (type: string) => (await item.getType(type)).text();
    return { text: await read('text/plain'), html: await read('text/html') };
  });
  expect(copied.text).toBe(
    [
      '성수 본점의 매출이 가장 높습니다.',
      '• 반품은 뺐습니다.',
      '매장\t매출\t증감률\n성수 본점\t184,203,100\t7.03%\n<script>alert(1)</script> 001\t-61,500,000\t-',
      '기간: 2026-08-01 ~ 2026-08-31',
    ].join('\n\n'),
  );
  const pasted = await page.evaluate((html) => {
    const page = new DOMParser().parseFromString(html, 'text/html');
    return {
      scripts: page.querySelectorAll('script').length,
      strong: page.querySelector('strong')?.textContent,
      items: [...page.querySelectorAll('li')].map((item) => item.textContent),
      rows: [...page.querySelectorAll('tr')].map((row) =>
        [...row.children].map((cell) => cell.textContent),
      ),
      last: page.querySelector('p:last-of-type')?.textContent,
    };
  }, copied.html);
  expect(pasted).toEqual({
    scripts: 0,
    strong: '성수 본점',
    items: ['반품은 뺐습니다.'],
    rows: [
      ['매장', '매출', '증감률'],
      ['성수 본점', '184,203,100', '7.03%'],
      ['<script>alert(1)</script>\t001', '-61,500,000', '-'],
    ],
    last: '기간: 2026-08-01 ~ 2026-08-31',
  });
  // Back to what it was, ready to copy again.
  await expect(button).toBeVisible();
});
