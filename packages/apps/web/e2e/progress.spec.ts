import { conversationHistory } from './conversation-navigation';
import { expect, test, type Page } from '@playwright/test';
import { showcase } from './showcase';

// A question on its way, as the server reported it, without a premature detail the moment
// it is asked: before the path is known, only that it is being read; then the path
// that runs and the steps it has reached, never a step ahead, never a path it is not on;
// in the same compact horizontal timeline as an agent turn's work.
// PROGRESS_SHOTS=dir keeps a picture of each.

const NAME = 'e2e progress';
const shots = process.env.PROGRESS_SHOTS;
const made: string[] = [];
test.afterEach(async ({ request }) => {
  for (const id of made.splice(0)) {
    await request.delete(`/api/projects/${id}`, { data: { confirm: NAME } });
  }
});

const running = (question: string, live: Record<string, unknown>) => ({
  id: 'q1',
  conversation_id: 'c1',
  question,
  asked_at: new Date().toISOString(),
  finished_at: null,
  status: 'running',
  error: '',
  answer: null,
  term_answer: null,
  knowledge_added: null,
  stage: '',
  step: '',
  ...live,
});

async function watching(page: Page, question: ReturnType<typeof running>) {
  const created = await page.request.post('/api/projects', {
    data: { name: NAME, description: '' },
  });
  const { id } = await created.json();
  made.push(id);
  await showcase(page, id);
  // The conversation's one question, still on its way, read again as the page polls it.
  await page.route(`**/api/projects/${id}/chat/conversations`, (r) =>
    r.fulfill({
      json: {
        conversations: [
          {
            id: 'c1',
            title: question.question,
            created_at: '',
            updated_at: '2026-10-04T10:00:00Z',
          },
        ],
      },
    }),
  );
  await page.route(`**/api/projects/${id}/chat/conversations/c1/questions`, (r) =>
    r.fulfill({ json: { questions: [question] } }),
  );
  await page.route(`**/api/projects/${id}/chat/questions/q1`, (r) => r.fulfill({ json: question }));
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto(`/projects/${id}`);
  await conversationHistory(page);
  await page
    .getByRole('button', { name: new RegExp(question.question) })
    .first()
    .click();
  const card = page.locator('.request-work').first();
  await expect(card).toBeVisible();
  await page.waitForTimeout(1200);
  return card;
}

const CASES = [
  ['1-hello-sent', running('안녕', {})],
  ['1-hello-reading', running('안녕', { stage: 'queryspec', step: 'interpret' })],
  ['2-data-reading', running('지난주 채널별 매출', { stage: 'queryspec', step: 'interpret' })],
  ['2-data-query', running('지난주 채널별 매출', { stage: 'queryspec', step: 'query' })],
  ['2-data-review', running('지난주 채널별 매출', { stage: 'queryspec', step: 'review' })],
  [
    '3-fall-ontop',
    running('지난주 채널별 매출', { stage: 'ontop', step: '', tried: ['queryspec'] }),
  ],
  [
    '3-fall-direct',
    running('지난주 채널별 매출', { stage: 'direct', step: '', tried: ['queryspec', 'ontop'] }),
  ],
] as const;

for (const [name, question] of CASES) {
  test(`progress: ${name}`, async ({ page }) => {
    const card = await watching(page, question);
    if (shots) await card.locator('xpath=..').screenshot({ path: `${shots}/${name}.png` });
    const status = card.getByRole('status', { name: '생각 중' });
    await expect(status).toHaveAttribute('aria-label', '생각 중');
    await expect(status.locator('img')).toHaveAttribute('src', '/brand-mark.svg');
    await expect(card.locator('.current-stage')).toHaveCount(0);
    expect((await status.boundingBox())!.height).toBeCloseTo(32, 3);
  });
}
