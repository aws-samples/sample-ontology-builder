import { conversationHistory } from './conversation-navigation';
import { expect, test, type Page } from '@playwright/test';
import { showcase, showcaseQuestions } from './showcase';

// How the question was read, on the answer itself and quietly:
// the server's words for a reader (reason_shown), between the chart and the notes, two
// lines and the rest a click away; and the chart's last time labels never run into each
// other. REASON_SHOTS=dir keeps the pictures.

const NAME = 'e2e answer reason';
const shots = process.env.REASON_SHOTS;
const made: string[] = [];
test.afterEach(async ({ request }) => {
  for (const id of made.splice(0)) {
    await request.delete(`/api/projects/${id}`, { data: { confirm: NAME } });
  }
});

const REASON =
  "'최근 30일'은 데이터가 2026-09-28까지만 있어 data_until(2026-09-28) 기준 period_relative(last_n_days)로 " +
  '해석했습니다. 방문자는 sessions 테이블(shop.sessions, event 테이블)의 visitors 지표를 day별로 집계했습니다. ' +
  '하루라도 값이 없는 날은 비워 두었고, 순위는 offset=0, top.n=30으로 표현했습니다.';
const SHOWN =
  "'최근 30일'은 데이터가 2026-09-28까지만 있어 데이터가 있는 마지막 날(2026-09-28) 기준 " +
  '2026-08-30~2026-09-28로 해석했습니다. 방문자는 Sessions 테이블(event 테이블)의 Visitors 지표를 ' +
  'Day별로 집계했습니다.';

async function asking(page: Page, width?: number) {
  const created = await page.request.post('/api/projects', {
    data: { name: NAME, description: '' },
  });
  const { id } = await created.json();
  made.push(id);
  await showcase(page, id);
  const daily = showcaseQuestions.find((q) => q.id === 'q4')!;
  // Twenty-eight days, July 1st to 28th: on a narrow card the old thinning drew the 25th
  // into the 28th (and the 27th over the 28th).
  const july = Array.from({ length: 28 }, (_, i) => [
    `2026-07-${String(i + 1).padStart(2, '0')}`,
    String(52000 + i * 620 + Math.round(Math.sin(i * 0.9) * 6400)),
  ]);
  const question = {
    ...daily,
    answer: {
      ...daily.answer,
      rows: july,
      spec: { ...daily.answer.spec, reason: REASON },
      reason_shown: SHOWN,
      notes: [
        { code: 'text', params: { text: SHOWN }, text: SHOWN },
        { code: 'answer.truncated', params: { limit: 500 }, text: '' },
      ],
    },
  };
  await page.route(`**/api/projects/${id}/chat/conversations/c1/questions`, (r) =>
    r.fulfill({ json: { questions: [question] } }),
  );
  await page.setViewportSize({ width: width ?? 1280, height: 900 });
  await page.goto(`/projects/${id}`);
  await conversationHistory(page);
  await page
    .getByRole('button', { name: new RegExp(showcaseQuestions[0].question) })
    .first()
    .click();
  const card = page.locator('.qa-answer').first();
  await expect(card.getByRole('group', { name: /추이/ })).toBeVisible();
  await page.waitForTimeout(1500);
  return card;
}

/** The ink of quiet words, whose contrast styles/glass-contrast.test.ts keeps. */
const mutedInk = (page: Page) =>
  page.evaluate(() => {
    const probe = document.createElement('span');
    probe.style.color = 'var(--muted)';
    document.body.append(probe);
    const color = getComputedStyle(probe).color;
    probe.remove();
    return color;
  });

test('how the question was read is on the answer, quiet, between the chart and the notes', async ({
  page,
}) => {
  // A card narrow enough for the reading to run past its two lines, so the rest is a click
  // away (on a wide card it fits, and no button is shown).
  const card = await asking(page, 390);
  if (shots) await card.screenshot({ path: `${shots}/1-card.png` });
  const reason = card.locator('.answer-reason p');
  await expect(reason).toHaveText(SHOWN);
  // None of the spec's words or the catalog's names: the reader's words alone.
  await expect(reason).not.toContainText('data_until');
  await expect(reason).not.toContainText('period_relative');
  await expect(reason).not.toContainText('shop.sessions');
  // After the chart, before the notes.
  const order = await card.evaluate((el) => {
    const at = (s: string) => [...el.querySelectorAll('*')].indexOf(el.querySelector(s)!);
    return [at('.trend'), at('.answer-reason'), at('.answer-notes-toggle')];
  });
  expect(order[0]).toBeLessThan(order[1]);
  expect(order[1]).toBeLessThan(order[2]);
  // Quiet: the muted ink, no box of its own.
  const look = await reason.evaluate((el) => {
    const s = getComputedStyle(el);
    const box = getComputedStyle(el.parentElement!);
    return { color: s.color, border: box.borderTopWidth, background: box.backgroundColor };
  });
  expect(look.color).toBe(await mutedInk(page));
  expect(look.border).toBe('0px');
  expect(look.background).toBe('rgba(0, 0, 0, 0)');
  // Two lines, and the rest a click away.
  const lines = await reason.evaluate(
    (el) => el.clientHeight / parseFloat(getComputedStyle(el).lineHeight),
  );
  expect(Math.round(lines)).toBeLessThanOrEqual(2);
  await card.getByRole('button', { name: '더 보기' }).click();
  await expect(card.getByRole('button', { name: '접기' })).toHaveAttribute('aria-expanded', 'true');
  if (shots) await card.screenshot({ path: `${shots}/1-card-open.png` });
});

test("a chart's numbers and times are in the ink of quiet words, not fainter", async ({ page }) => {
  const card = await asking(page, 1440);
  const inks = await card
    .locator('.trend-tick-y, .trend-tick-x')
    .evaluateAll((ticks) => ticks.map((tick) => getComputedStyle(tick).color));
  expect(inks.length).toBeGreaterThan(4);
  expect([...new Set(inks)]).toEqual([await mutedInk(page)]);
});

test("a chart's time labels never run into each other, the last two either", async ({ page }) => {
  const card = await asking(page, 390);
  const plot = card.getByRole('group', { name: /추이/ });
  if (shots) await plot.screenshot({ path: `${shots}/2-axis.png` });
  const boxes = await plot.evaluate((el) =>
    [...el.querySelectorAll<HTMLElement>('.trend-tick-x')].map((t) => {
      const r = t.getBoundingClientRect();
      return { left: r.left, right: r.right };
    }),
  );
  expect(boxes.length).toBeGreaterThan(2);
  for (let i = 1; i < boxes.length; i++) {
    expect(boxes[i].left).toBeGreaterThanOrEqual(boxes[i - 1].right + 4);
  }
});
