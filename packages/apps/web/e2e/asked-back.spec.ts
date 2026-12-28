import { expect, test, type Locator } from '@playwright/test';
import { askedBack, POINTS } from './asked-back';

let id: string;

test.beforeEach(async ({ request }) => {
  const made = await request.post('/api/projects', {
    data: { name: 'e2e asked back', description: '' },
  });
  id = (await made.json()).id;
});

test.afterEach(async ({ request }) => {
  await request.delete(`/api/projects/${id}`, { data: { confirm: 'e2e asked back' } });
});

/** Where each line of the words begins, and how far one point is from the next. */
const set = (words: Locator) =>
  words.evaluate((node) => {
    const lines = (of: Node) => {
      const range = document.createRange();
      range.selectNodeContents(of);
      const rows = new Map<number, number>();
      for (const box of range.getClientRects()) {
        if (box.width < 1) continue;
        const row = Math.round(box.bottom);
        rows.set(row, Math.min(rows.get(row) ?? Infinity, box.left));
      }
      return [...rows.values()];
    };
    const points = [...node.querySelectorAll('li')];
    return {
      text: node.textContent,
      left: node.getBoundingClientRect().left,
      wide: node.scrollWidth - node.clientWidth,
      points: points.map((point) => {
        const number = point.querySelector('.asked-number')!;
        const words = [...point.childNodes].filter((child) => child !== number);
        return { number: lines(number)[0], words: words.flatMap(lines) };
      }),
      gaps: points
        .slice(1)
        .map(
          (point, i) =>
            point.getBoundingClientRect().top - points[i].getBoundingClientRect().bottom,
        ),
    };
  });

for (const language of ['ko', 'en', 'ja'] as const)
  test(`the points of a question back stand apart, each on one left edge, in ${language}`, async ({
    page,
  }) => {
    await page.addInitScript((l) => localStorage.setItem('knoria.language', l), language);
    await page.setViewportSize({ width: 390, height: 844 });
    await askedBack(page, id, 'Stores at risk', [
      { question: 'Stores at risk', term: 'risk', words: POINTS[language] },
    ]);
    const words = page.locator('.asked-words');
    await expect(words.getByRole('listitem')).toHaveCount(3);
    const seen = await set(words);
    expect(seen.text).toBe(POINTS[language]);
    expect(seen.wide).toBeLessThanOrEqual(0);
    for (const point of seen.points) {
      expect(point.words.length).toBeGreaterThan(1);
      expect(Math.abs(point.number - seen.left)).toBeLessThan(1);
      // Its number hangs in the margin; every line of it begins on the edge of the first.
      for (const line of point.words) expect(Math.abs(line - point.words[0])).toBeLessThan(1.5);
      expect(point.words[0]).toBeGreaterThan(point.number + 12);
    }
    for (const gap of seen.gaps) expect(gap).toBeGreaterThanOrEqual(6);
  });

test('numbers in brackets inside a paragraph are left in it', async ({ page }) => {
  const words =
    '"단골"의 뜻을 정해 주세요. (1) 한 달에 두 번 이상 산 고객인지, (2) 최근 12개월 구매액이 200만 원을 넘은 고객인지에 따라 달라집니다. (2)라면 (a) 취소한 주문을 뺄지도 알려 주세요.';
  await askedBack(page, id, '단골 수', [{ question: '단골 수', term: '단골', words }]);
  const asked = page.locator('.asked-words');
  await expect(asked).toHaveText(words);
  await expect(asked.getByRole('list')).toHaveCount(0);
});

test('the field grows with an answer to several points, and scrolls only past its tallest', async ({
  page,
}) => {
  await askedBack(page, id, '이탈 위험이 높은 매장', [
    { question: '이탈 위험이 높은 매장', term: '이탈 위험 지수', words: POINTS.ko },
  ]);
  const field = page.getByRole('textbox', { name: '이탈 위험 지수의 뜻' });
  const room = () => field.evaluate((node: HTMLTextAreaElement) => node.clientHeight);
  const hidden = () =>
    field.evaluate((node: HTMLTextAreaElement) => node.scrollHeight - node.clientHeight);
  const empty = await room();
  await field.click();
  await field.pressSequentially('1번은 매장 코드로 해 주세요.');
  await expect(field).toHaveJSProperty('clientHeight', empty);
  for (const line of ['2번은 맞아요.', '3번은 20줄로 보여 주세요.', '나머지는 맞아요.']) {
    await field.press('Shift+Enter');
    await field.pressSequentially(line);
    expect(await hidden()).toBeLessThanOrEqual(0);
  }
  expect(await room()).toBeGreaterThan(empty + 15);
  await field.fill(Array.from({ length: 40 }, (_, i) => `${i + 1}번`).join('\n'));
  expect(await room()).toBeLessThanOrEqual(300);
  expect(await hidden()).toBeGreaterThan(100);
});

for (const width of [1440, 390])
  test(`one question back is read from its first line and answered where it stands at ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: width > 600 ? 900 : 700 });
    await askedBack(page, id, '이탈 위험이 높은 매장', [
      { question: '이탈 위험이 높은 매장', term: '이탈 위험 지수', words: POINTS.ko },
    ]);
    const sent: unknown[] = [];
    let refuse = true;
    await page.route(`**/api/projects/${id}/chat/turns`, async (route) => {
      sent.push(route.request().postDataJSON());
      if (refuse)
        return route.fulfill({ status: 503, json: { detail: '잠시 뒤 다시 보내 주세요.' } });
      return route.abort();
    });
    const card = page.locator('.conversation-choices .clarify');
    const thread = page.locator('.question-thread');
    // Nothing to step through and nothing to look over: the question, its answer, and sending it.
    await expect(card).toBeVisible();
    await expect(thread.getByRole('tab')).toHaveCount(0);
    await expect(card.locator('.asked-words > p').first()).toBeInViewport({ ratio: 1 });
    // Only the conversation scrolls: nothing in the card does.
    expect(
      await card.evaluate((node) =>
        [node, ...node.querySelectorAll('*')].some(
          (part) =>
            part.scrollHeight > part.clientHeight + 1 &&
            /auto|scroll/.test(getComputedStyle(part).overflowY),
        ),
      ),
    ).toBe(false);
    const field = card.getByRole('textbox', { name: '이탈 위험 지수의 뜻' });
    const answer = card.getByRole('button', { name: '답하기' });
    const first = card.locator('.asked-words > p').first();
    const top = async () => Math.round((await first.boundingBox())!.y);
    const opened = await top();
    await thread.hover();
    await page.mouse.wheel(0, 2000);
    await expect(field).toBeInViewport({ ratio: 1 });
    await expect(answer).toBeInViewport({ ratio: 1 });
    // The way back to it from the box below leads to its first line again.
    await page.getByRole('button', { name: '선택하기' }).click();
    await expect.poll(top).toBe(opened);
    await expect(card).toBeFocused();
    await page.mouse.wheel(0, 2000);
    await expect(answer).toBeDisabled();
    await field.click();
    await field.press('Enter');
    expect(sent).toEqual([]);
    await field.pressSequentially('연체일 합계로 계산해 주세요.');
    await field.press('Shift+Enter');
    await field.pressSequentially('1번은 매장 코드로 해 주세요.');
    expect(sent).toEqual([]);
    const written = '연체일 합계로 계산해 주세요.\n1번은 매장 코드로 해 주세요.';
    await answer.dblclick();
    // Not taken: said once, and what was written stands to be sent again.
    await expect(card.getByRole('alert')).toBeVisible();
    await expect(field).toHaveValue(written);
    const reply = expect.objectContaining({
      question: '이탈 위험이 높은 매장',
      reply_to: 'ask-1',
      reply: { text: written, remember: false },
    });
    expect(sent).toEqual([reply]);
    refuse = false;
    await field.press('Enter');
    await expect.poll(() => sent).toEqual([reply, reply]);
  });

for (const [width, height] of [
  [1440, 900],
  [390, 760],
])
  test(`several questions back show all of each, the buttons in one place, at ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height });
    await askedBack(page, id, '지난 분기 요약', [
      {
        question: '지난 분기 매출',
        kind: 'choice',
        term: '기간',
        words: '어느 기간의 매출을 볼까요?',
        options: ['2026년 8월', '최근 30일'],
      },
      { question: '이탈 위험이 높은 매장', term: '이탈 위험 지수', words: POINTS.ko },
    ]);
    const card = page.locator('.conversation-choices .clarification-group');
    const panel = card.getByRole('tabpanel');
    const next = card.locator('.scope-selection-footer').getByRole('button').last();
    const hidden = () => panel.evaluate((node) => node.scrollHeight - node.clientHeight);
    const at = async () => Math.round((await next.boundingBox())!.y);
    await expect(card).toHaveAttribute('data-choice-layout', '');
    // Drawn for their heights alone, and gone before anything can read them.
    await expect(card.locator('[data-choice-size]')).toHaveCount(0);
    await expect(next).toBeInViewport({ ratio: 1 });
    // As tall as the conversation is, it is read from its first line, also over a longer message.
    const title = card.getByRole('heading', { level: 3 });
    await expect(title).toBeInViewport({ ratio: 1 });
    await page.locator('#question').fill('먼저\n작년 것도\n보여 줘');
    await expect(title).toBeInViewport({ ratio: 1 });
    await expect(next).toBeInViewport({ ratio: 1 });
    await page.locator('#question').fill('');
    await expect(title).toBeInViewport({ ratio: 1 });
    const place = await at();
    await next.click();
    await expect(panel.getByRole('listitem')).toHaveCount(3);
    expect(await at()).toBe(place);
    const field = panel.getByRole('textbox', { name: '이탈 위험 지수의 뜻' });
    if (width > 600) {
      // It stands whole: nothing of the question or of its answer is past an edge.
      expect(await hidden()).toBeLessThanOrEqual(1);
      await expect(field).toBeInViewport({ ratio: 1 });
    } else {
      // As tall as the conversation is, the rest of it one scroll away, the buttons still there.
      await panel.hover();
      await page.mouse.wheel(0, 2000);
      await expect(field).toBeInViewport({ ratio: 1 });
      await expect(next).toBeInViewport({ ratio: 1 });
    }
    await field.click();
    await field.pressSequentially('연체일 합계로 계산해 주세요.');
    for (const line of ['1번은 매장 코드로', '2번은 맞아요', '3번은 20줄로', '나머지는 맞아요']) {
      await field.press('Enter');
      await field.pressSequentially(line);
    }
    // The line being written stays in sight, and so do the buttons.
    const end = await field.evaluate((node) => node.getBoundingClientRect().bottom);
    const edge = await panel.evaluate((node) => node.getBoundingClientRect().bottom);
    expect(end).toBeLessThanOrEqual(edge + 1);
    await expect(next).toBeInViewport({ ratio: 1 });
    // One's own words in place of a choice open their field in sight too.
    await card.getByRole('tab').first().click();
    await panel.getByText('직접 입력').click();
    await expect(panel.getByRole('textbox')).toBeInViewport({ ratio: 1 });
    await expect(next).toBeInViewport({ ratio: 1 });
  });
