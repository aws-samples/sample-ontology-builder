import { expect, test, type Page } from '@playwright/test';
import { showcase } from './showcase';

// A question on its way, as the server reported it (2026-10-04, the user: "질문 하자마자
// 이거 뜨는거 별로다"): before the path is known, only that it is being read; then the path
// that runs and the steps it has reached, never a step ahead, never a path it is not on;
// as the same row of chips an agent turn's work is (2026-10-28).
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
  await page.getByRole('button', { name: /대화 이력/ }).click();
  await page
    .getByRole('button', { name: new RegExp(question.question) })
    .first()
    .click();
  const card = page.locator('.qa-answer').first();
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
    const rail = card.locator('.progress-chips');
    const stations = rail.locator('.progress-chip-step');
    const states = rail.locator('.progress-chip');
    const titles = rail.locator('.progress-chip-name');
    const status = card.getByRole('status');
    // The one live display, as an agent turn's: a row of chips, never a vertical rail.
    await expect(card.locator('.question-progress-steps')).toHaveCount(0);
    if (name.startsWith('1-') || name === '2-data-reading') {
      // No engine is claimed before a data path is known.
      await expect(status).toHaveText('질문을 읽는 중');
      await expect(stations).toHaveCount(1);
      await expect(card).not.toContainText('QuerySpec');
      return;
    }
    if (name === '2-data-query') {
      await expect(titles).toHaveText(['해석', '조회 중…']);
      await expect(states.nth(0)).toHaveAttribute('data-state', 'done');
      await expect(states.nth(1)).toHaveAttribute('data-state', 'now');
    }
    if (name === '2-data-review') await expect(titles).toHaveText(['해석', '조회', '검토 중…']);
    if (name === '3-fall-ontop') {
      await expect(titles).toHaveText(['QuerySpec', 'Ontop']);
      await expect(states.nth(0)).toHaveAttribute('data-state', 'passed');
      await expect(status).toHaveText('QuerySpec로 표현되지 않아 Ontop으로 다시 풀어보는 중');
    }
    if (name === '3-fall-direct') {
      await expect(titles).toHaveText(['QuerySpec', 'Ontop', 'SQL']);
      await expect(states.nth(1)).toHaveAttribute('data-state', 'passed');
    }
    const bounds = await stations.evaluateAll((items) =>
      items.map((item) => ({
        top: item.getBoundingClientRect().top,
        left: item.getBoundingClientRect().left,
      })),
    );
    for (let i = 1; i < bounds.length; i++) {
      expect(bounds[i].left).toBeGreaterThan(bounds[i - 1].left);
      expect(Math.abs(bounds[i].top - bounds[0].top)).toBeLessThanOrEqual(1);
    }
    expect(await rail.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  });
}
