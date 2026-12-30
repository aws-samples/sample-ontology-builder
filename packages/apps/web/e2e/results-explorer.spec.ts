import { expect, test, type Locator, type Page } from '@playwright/test';
import { again, conversation } from './agent-turn';
import { IDS, parcels, TITLES, type Part } from './parcels';

// The results of one answer are read in the panel an answer's details open in, one at a time,
// from the answer's own place in the conversation: however far into them its reader goes, one
// press goes back to the same line of it.

const panel = (page: Page) => page.locator('.answer-explorer');
const close = (page: Page) => panel(page).getByRole('button', { name: '닫기', exact: true });
const results = (page: Page) => page.getByRole('button', { name: /^계산 결과/ });
const checks = (page: Page) =>
  page.locator('.calculation-summary').getByRole('button', { name: /^확인할 점/ });

/** The compound answer in the middle of a conversation: something asked before it, more after. */
async function answered(page: Page, change: (part: Part) => Part = (part) => part) {
  const c = await parcels(page);
  await c.begin();
  for (const id of IDS) await c.arrive(id);
  await c.write();
  const made = c.results.map(change);
  const root = await c.complete(made);
  const said = (id: string, asked_at: string, question: string, message: string) => ({
    ...c.root,
    id,
    question,
    asked_at,
    finished_at: asked_at,
    status: 'chat',
    answer: { ...root.answer, question, message },
    parts: [],
  });
  const words = (from: number) =>
    Array.from(
      { length: 6 },
      (_, i) => `${from + i}. 배송이 늦어진 까닭을 창고와 날씨로 나눠 적었습니다.`,
    ).join('\n');
  const older = said('older', '2026-01-01T00:00:00Z', '작년에는 어땠나요?', words(1));
  const later = ['later-1', 'later-2'].map((id, i) =>
    said(
      id,
      new Date(Date.now() + 1000 * (i + 1)).toISOString(),
      '창고별로도 알려 주세요.',
      words(11 + i * 10),
    ),
  );
  const thread = (parts: unknown[] = made, said: unknown = root) =>
    c.setQuestions([older, said, c.split, ...parts, ...later]);
  thread();
  await page.reload();
  await expect(page.getByRole('region', { name: '설명' })).toBeAttached();
  await expect(page.getByText('26. 배송이 늦어진 까닭을')).toBeVisible();
  return { ...c, answer: root, made, thread };
}

/** Brings it that far down what the thread shows: a little over the middle, unless said. */
async function bring(page: Page, target: Locator, down = 0.45) {
  await target.evaluate((element, down) => {
    const thread = element.closest('.question-thread')!;
    const box = thread.getBoundingClientRect();
    thread.scrollTop += element.getBoundingClientRect().top - box.top - box.height * down;
  }, down);
  await page.waitForTimeout(150);
}

/** Where the thread is: how far down it stands what was pressed, and the first line in full
 * view, with its height. */
async function place(page: Page, pressed: Locator) {
  const button = await pressed.evaluate((element) => {
    const thread = element.closest('.question-thread')!;
    return element.getBoundingClientRect().top - thread.getBoundingClientRect().top;
  });
  const line = await page.locator('.question-thread').evaluate((thread) => {
    const box = thread.getBoundingClientRect();
    const all = [...thread.querySelectorAll('p, td, th, li, h3, dt, summary')];
    const first = all.find((one) => {
      const { top, height } = one.getBoundingClientRect();
      return height > 0 && top >= box.top + 4;
    })!;
    return {
      text: first.textContent!.slice(0, 40),
      top: first.getBoundingClientRect().top - box.top,
    };
  });
  return { button, line };
}

/** Nothing lies over it: what is pressed there is the button itself. */
async function clear(button: Locator) {
  await expect(button).toBeVisible();
  expect(
    await button.evaluate((element) => {
      const { left, top, width, height } = element.getBoundingClientRect();
      const inside =
        left >= 0 && top >= 0 && left + width <= innerWidth && top + height <= innerHeight;
      const over = document.elementFromPoint(left + width / 2, top + height / 2);
      return inside && (over === element || element.contains(over));
    }),
  ).toBe(true);
}

const pick = async (page: Page, index: number) => {
  const chip = panel(page).getByRole('button', { name: `0${index + 1} ${TITLES[index]}` });
  if (await chip.isVisible()) await chip.click();
  else await panel(page).getByRole('combobox', { name: '볼 결과' }).selectOption(IDS[index]);
};
/** To the end of what is read there, however long it still grows as it is drawn: in a low
 * window its page scrolls, else its own box. */
async function toBottom(box: Locator) {
  let height = 0;
  await expect
    .poll(
      async () => {
        const before = height;
        height = await box.evaluate((element) => {
          for (const one of [element, element.parentElement!]) one.scrollTop = one.scrollHeight;
          return element.scrollHeight;
        });
        return height === before;
      },
      { intervals: [120] },
    )
    .toBe(true);
}

const WINDOWS = [
  { name: 'beside the conversation', width: 1440, height: 1000 },
  { name: 'over part of it', width: 1204, height: 900 },
  { name: 'on a phone', width: 390, height: 844, touch: true },
  { name: 'on a narrow phone', width: 320, height: 568, touch: true },
  { name: 'on a phone on its side', width: 740, height: 360, touch: true },
];
for (const { name, width, height, touch = false } of WINDOWS)
  test.describe(name, () => {
    test.use({ viewport: { width, height }, hasTouch: touch });
    const press = (target: Locator) => (touch ? target.tap() : target.click());

    test('the last line of the longest query is one press from where the reader was', async ({
      page,
    }) => {
      const c = await answered(page);
      try {
        const opener = results(page);
        await expect(opener).toHaveText('계산 결과 4개와 근거');
        await bring(page, opener);
        const before = await place(page, opener);
        await press(opener);
        await expect(panel(page).getByRole('heading', { level: 2 })).toHaveText('계산 결과 4개');
        await clear(close(page));
        // Nothing of the four is put into the conversation, and what was pressed has not moved.
        await expect(page.locator('.question-thread [data-in-report]')).toHaveCount(4);
        expect(Math.abs((await place(page, opener)).button - before.button)).toBeLessThan(2);

        await pick(page, 3);
        const page4 = panel(page).locator('[data-result="ranks"]');
        await press(page4.getByRole('button', { name: 'SQL 보기' }));
        await expect(page.locator('dialog[open]')).toHaveCount(0);
        const body = page4.locator('.answer-explorer-body');
        await toBottom(body);
        await expect(page4.getByText('ORDER BY', { exact: false }).last()).toBeInViewport();
        await clear(close(page));
        await press(close(page));
        await expect(panel(page)).toHaveCount(0);
        await expect(opener).toBeFocused();
        const after = await place(page, opener);
        expect(Math.abs(after.button - before.button)).toBeLessThan(2);
        expect(after.line.text).toBe(before.line.text);
        expect(Math.abs(after.line.top - before.line.top)).toBeLessThan(2);

        // Again, it is on the one last read.
        await press(opener);
        await expect(page4).toBeVisible();
        await press(close(page));
      } finally {
        await c.clean();
      }
    });

    test('what is to be checked is read result by result, and Escape goes back from its end', async ({
      page,
    }) => {
      const c = await answered(page);
      try {
        const opener = checks(page);
        await expect(opener).toHaveText('확인할 점 4');
        await bring(page, opener);
        const before = await place(page, opener);
        await press(opener);
        const list = panel(page).getByRole('region', { name: '결과별로 확인할 점' });
        await expect(list.getByRole('heading', { level: 3 })).toHaveText(
          TITLES.map((title, i) => `0${i + 1} ${title}`),
        );
        await toBottom(list);
        await clear(close(page));
        const last = list.locator('section').last();
        await expect(last.getByText('배송 완료', { exact: false }).last()).toBeInViewport();
        await press(last.getByRole('button', { name: '이 결과 보기' }));
        await expect(panel(page).locator('[data-result="ranks"]:not([hidden])')).toBeVisible();
        await page.keyboard.press('Escape');
        await expect(panel(page)).toHaveCount(0);
        await expect(opener).toBeFocused();
        const after = await place(page, opener);
        expect(Math.abs(after.button - before.button)).toBeLessThan(2);
        expect(after.line.text).toBe(before.line.text);
      } finally {
        await c.clean();
      }
    });
  });

test('another result is looked at without losing the row picked, the tab or what is being written', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  const c = await answered(page);
  try {
    // A row pressed in the answer opens its own result on that row.
    const row = page.locator('[data-result-id="top"] tbody tr').nth(2);
    await bring(page, row);
    await row.getByRole('button').click();
    const top = panel(page).locator('[data-result="top"]');
    await expect(top.getByText('317.768').first()).toBeVisible();
    await top.getByRole('button', { name: '도움이 안 됐어요' }).click();
    await top
      .getByRole('textbox', { name: '무엇이 아쉬웠나요? (선택)' })
      .fill('날씨도 함께 보고 싶어요');

    await pick(page, 1);
    await expect(top).toBeHidden();
    await expect(panel(page).locator('[data-result="urgency"]')).toBeVisible();
    await panel(page)
      .locator('[data-result="urgency"]')
      .getByRole('tab', { name: '이 답을 만든 과정' })
      .click();
    await pick(page, 2);
    await expect(top.getByText('317.768').first()).toBeVisible();
    await pick(page, 1);
    await expect(
      panel(page).locator('[data-result="urgency"]').getByRole('tab', { selected: true }),
    ).toHaveText('이 답을 만든 과정');
    await pick(page, 2);
    const writing = top.getByRole('textbox', { name: '무엇이 아쉬웠나요? (선택)' });
    await expect(writing).toHaveValue('날씨도 함께 보고 싶어요');

    // Escape leaves what is being written first, then the panel; opened again it is there.
    await writing.focus();
    await page.keyboard.press('Escape');
    await expect(panel(page)).toBeVisible();
    await expect(writing).toHaveCount(0);
    await page.keyboard.press('Escape');
    await expect(panel(page)).toHaveCount(0);
    await results(page).click();
    await expect(writing).toHaveValue('날씨도 함께 보고 싶어요');
  } finally {
    await c.clean();
  }
});

test('a wide result is read to its last column and its last row, and closed from there', async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const c = await answered(page);
  try {
    await bring(page, results(page));
    await results(page).click();
    await pick(page, 3);
    const ranks = panel(page).locator('[data-result="ranks"]');
    await ranks.getByRole('button', { name: '표로 보기' }).click();
    const frame = panel(page).getByRole('region', { name: '결과 표' }).last();
    await expect(frame).toBeVisible();
    await frame.evaluate((box) => {
      box.scrollLeft = box.scrollWidth;
      box.scrollTop = box.scrollHeight;
    });
    await expect(frame.getByText('상위 5개 공통 개수')).toBeInViewport();
    await clear(close(page));
    // Only the table and what is read move: the page itself never does.
    expect(
      await page.evaluate(
        () => document.scrollingElement!.scrollWidth <= innerWidth && scrollX === 0,
      ),
    ).toBe(true);
    await close(page).click();
    await expect(panel(page)).toHaveCount(0);
  } finally {
    await c.clean();
  }
});

test('an answer that comes while the panel is open neither takes its place nor moves the thread', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  const c = await parcels(page);
  try {
    // An earlier answer of the same four results, over the question being answered now.
    const [asked_at, finished_at] = ['2026-01-01T00:00:00Z', '2026-01-01T00:01:00Z'];
    const told = (id: string, message: string, parts: string[] = []) => ({
      ...c.root,
      id,
      asked_at,
      finished_at,
      status: 'chat',
      parts,
      answer: { ...c.child.answer, status: 'chat', message, rows: [], columns: [], sql: '' },
    });
    const before = told('before', '네 가지를 확인했습니다.', IDS);
    const parts = c.results.map((part) => ({
      ...part,
      agent_turn_id: 'before',
      parent_id: undefined,
      asked_at,
      finished_at,
    }));
    c.setEarlier([
      { ...c.turn, id: 'before', status: 'completed', question_ids: IDS, finished_at },
    ]);
    c.setQuestions([before, ...parts, c.root]);
    await c.progress({ draft: '' });
    await again(page);
    const opener = results(page);
    await expect(opener).toHaveText('계산 결과 4개와 근거');
    // Well over the end: a reader near it goes on with what is said of the question under way.
    await bring(page, opener, 0.7);
    const from = await place(page, opener);
    await opener.click();
    await pick(page, 1);
    const kept = panel(page).locator('[data-result="urgency"]');
    await expect(kept).toBeVisible();

    const final = {
      ...told(c.root.id, '새로 온 답입니다.\n\n'.repeat(12)),
      asked_at: c.root.asked_at,
      finished_at: new Date().toISOString(),
    };
    c.setQuestions([before, ...parts, final]);
    await c.progress({ status: 'completed' });
    await c.emit({ type: 'answer', question_id: final.id, question: final, answer: final.answer });
    await c.emit({ type: 'done', question_id: final.id });
    await expect(page.getByText('새로 온 답입니다.').first()).toBeAttached();
    await expect(panel(page).getByRole('heading', { level: 2 })).toHaveText('계산 결과 4개');
    await expect(kept).toBeVisible();
    await close(page).click();
    await expect(opener).toBeFocused();
    const back = await place(page, opener);
    expect(Math.abs(back.button - from.button)).toBeLessThan(2);
    expect(back.line.text).toBe(from.line.text);
    // The new one is told of where it is, not gone to.
    await expect(page.getByRole('button', { name: '맨 아래로' })).toBeVisible();
  } finally {
    await c.clean();
  }
});

test('a result withdrawn leaves the panel and its list at once, and none takes its place', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  const c = await answered(page);
  try {
    await bring(page, results(page));
    await results(page).click();
    await pick(page, 2);
    await expect(
      panel(page).locator('[data-result="top"]').getByText('C-2043 · D-5107', { exact: true }),
    ).toBeVisible();
    c.thread(
      c.made.map((part) =>
        part.id === 'top' ? { ...part, status: 'cancelled', answer: null, revision: 9 } : part,
      ),
    );
    await again(page);
    await expect(page.getByText('C-2043')).toHaveCount(0);
    await expect(
      panel(page).getByText('이 결과는 이제 볼 수 없습니다. 다른 결과를 고르세요.'),
    ).toBeVisible();
    await expect(panel(page).locator('.results-chips button')).toHaveCount(3);
    await pick(page, 1);
    await expect(panel(page).locator('[data-result="urgency"]')).toBeVisible();

    // None of it is theirs to read any more, what was said of them included: the panel goes.
    const held = { answer: null, withheld: 'access.tables', revision: 10 };
    c.thread(
      c.made.map((part) => ({ ...part, ...held })),
      { ...c.answer, ...held },
    );
    await again(page);
    await expect(panel(page)).toHaveCount(0);
    for (const value of ['134', 'D-6117', '398'])
      await expect(page.locator('.question-thread').getByText(value, { exact: true })).toHaveCount(
        0,
      );
  } finally {
    await c.clean();
  }
});

test('the results there are can be read while the others are counted, and join them as they come', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  const c = await parcels(page);
  try {
    await c.begin();
    await c.arrive('urgency');
    const opener = results(page);
    // How many there will be is not known, so it is not said.
    await expect(opener).toHaveText('계산 결과와 근거');
    await opener.click();
    await expect(panel(page).getByRole('heading', { level: 2 })).toHaveText('계산 결과와 근거');
    await expect(panel(page).locator('[data-result="urgency"]')).toBeVisible();
    for (const id of ['counts', 'top', 'ranks'] as const) await c.arrive(id);
    await expect(panel(page).locator('.results-chips button')).toHaveText(
      TITLES.map((title, i) => `0${i + 1} ${title}`),
    );
    await expect(panel(page).locator('[data-result="urgency"]')).toBeVisible();
    await c.write();
    await c.complete();
    await expect(panel(page).getByRole('heading', { level: 2 })).toHaveText('계산 결과 4개');
    await expect(panel(page).locator('[data-result="urgency"]')).toBeVisible();
    await close(page).click();
    await expect(results(page)).toHaveText('계산 결과 4개와 근거');
  } finally {
    await c.clean();
  }
});

test('a row pressed in the answer is what the panel shows, and its table has the focus back', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  const c = await answered(page);
  try {
    const table = page.locator('[data-result-id="urgency"] .answer-table-wrap');
    const cell = (text: string) => table.getByText(text, { exact: true });
    await bring(page, table);
    // On its figure: the row itself, whose name alone is a button.
    await cell('93').click();
    const urgency = panel(page).locator('[data-result="urgency"]');
    const query = urgency.getByRole('region', { name: 'SQL' });
    await expect(urgency.getByRole('region', { name: '선택한 결과' })).toContainText('93');
    await urgency.getByRole('button', { name: 'SQL 보기' }).click();
    await expect(query).toBeVisible();
    await cell('96').click();
    await expect(query).toHaveCount(0);
    await expect(urgency.getByRole('region', { name: '선택한 결과' })).toContainText('96');
    await page.keyboard.press('Escape');
    await expect(panel(page)).toHaveCount(0);
    await expect(table).toBeFocused();
  } finally {
    await c.clean();
  }
});

/** How far a thread is from its last line. */
const fromEnd = (page: Page) =>
  page
    .locator('.question-thread')
    .evaluate((thread) => Math.round(thread.scrollHeight - thread.clientHeight - thread.scrollTop));

test('another conversation is opened at its end, however the last one was being read', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 700 });
  const c = await parcels(page);
  try {
    await c.begin();
    for (const id of ['urgency', 'counts'] as const) await c.arrive(id);
    await expect(page.locator('[data-result-id="urgency"]')).toBeInViewport();
    await results(page).click();
    await close(page).click();
    await page
      .getByRole('region', { name: '대화 이력' })
      .getByRole('listitem')
      .getByRole('button')
      .first()
      .click();
    await expect(page.locator('[data-result-id="urgency"]')).toHaveCount(0);
    await expect(page.locator('.question-thread .qa-card').last()).toBeInViewport();
    await expect.poll(() => fromEnd(page)).toBeLessThan(8);
    expect(await page.locator('.question-thread').evaluate((one) => one.scrollTop)).toBeGreaterThan(
      200,
    );
  } finally {
    await c.clean();
  }
});

for (const width of [1440, 900])
  test(`details looked at from the end leave what comes after them followed at ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 560 });
    const c = await conversation(page);
    try {
      const lines = (count: number) =>
        Array.from({ length: count }, (_, i) => `${i + 1}번째 값의 뜻을 풀어 적습니다.`).join(
          '\n\n',
        );
      const child = { ...c.child, project_id: c.id, revision: 2 };
      c.setQuestions([c.root, child]);
      await c.progress({ model_calls: 2, question_ids: [child.id] });
      await c.emit({
        type: 'result_ready',
        turn_id: c.root.id,
        part_id: child.id,
        call_id: 'calculation',
        index: 0,
        of: 1,
        ready_at: new Date().toISOString(),
        elapsed_ms: 2000,
        question: child,
      });
      await expect.poll(() => fromEnd(page)).toBeLessThan(8);
      await page.locator('.question-thread').getByRole('button', { name: '자세히 보기' }).click();
      await expect(panel(page)).toBeVisible();
      await close(page).click();
      await expect(panel(page)).toHaveCount(0);
      await expect.poll(() => fromEnd(page)).toBeLessThan(8);
      await page.waitForTimeout(3200);
      await c.finish([child], lines(20));
      await expect(page.getByText('19번째 값의 뜻을')).toBeAttached();
      await expect.poll(() => fromEnd(page)).toBeLessThan(8);
    } finally {
      await c.clean();
    }
  });
