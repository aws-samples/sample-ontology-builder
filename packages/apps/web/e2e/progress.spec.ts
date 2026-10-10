import { expect, test, type Page } from '@playwright/test';
import { showcase } from './showcase';

// A question on its way, as the server reported it (2026-10-04, the user: "질문 하자마자
// 이거 뜨는거 별로다"): before the path is known, only that it is being read; then the path
// that runs and the steps it has reached, never a step ahead, never a path it is not on.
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
    const rail = card.locator('.rail');
    const status = card.getByRole('status');
    if (name.startsWith('1-') || name === '2-data-reading') {
      // Not known yet whether it is a data question: no path, no steps.
      await expect(status).toHaveText('질문을 읽는 중');
      await expect(rail).toHaveCount(0);
      await expect(card).not.toContainText('QuerySpec');
      return;
    }
    const stations = rail.locator('.rail-stations li');
    if (name === '2-data-query') {
      await expect(rail.locator('.rail-path')).toHaveText('QuerySpec');
      await expect(stations).toHaveText(['해석', '조회']);
      await expect(stations.nth(0)).toHaveAttribute('data-state', 'done');
      await expect(stations.nth(1)).toHaveAttribute('data-state', 'now');
    }
    if (name === '2-data-review') await expect(stations).toHaveText(['해석', '조회', '검토']);
    if (name === '3-fall-ontop') {
      // The rail is the paths: the one trying is its last station, not a badge besides.
      await expect(rail.locator('.rail-path')).toHaveCount(0);
      await expect(stations).toHaveText(['QuerySpec', 'Ontop']);
      await expect(stations.nth(0)).toHaveAttribute('data-state', 'passed');
      await expect(status).toHaveText('QuerySpec로 표현되지 않아 Ontop으로 다시 풀어보는 중');
    }
    if (name === '3-fall-direct') {
      await expect(stations).toHaveText(['QuerySpec', 'Ontop', 'SQL']);
      await expect(stations.nth(1)).toHaveAttribute('data-state', 'passed');
    }
    // The light rests at the station reached: it never travels on toward one not reached.
    const lit = await rail.locator('.rail-lit').evaluate((el) => el.getBoundingClientRect().right);
    // The station is where its zero-wide item stands; its node is drawn over that point.
    const now = await rail
      .locator('.rail-stations [data-state="now"]')
      .evaluate((el) => el.getBoundingClientRect().left);
    expect(Math.abs(lit - now)).toBeLessThan(3);
  });
}
