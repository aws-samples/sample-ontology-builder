import { expect, test, type Page } from '@playwright/test';
import { again } from './agent-turn';
import { IDS, parcels, TITLES, VALUES, type Part, type ResultId } from './parcels';

// An answer made of several results is one report from when its question is taken apart to its
// last word: each result has its place from then on and comes in there, and keeps its nodes and
// its height on the screen while others come in (before it or after it) and when the explanation
// is added under them.

const report = (page: Page) => page.getByRole('region', { name: '분석 결과' });

/** Where each result's own value stands in the thread now, whether it is within what the thread
 * shows, and whether it is the same element as when it was first seen. */
async function places(page: Page) {
  return page.evaluate((values) => {
    const w = window as unknown as { seen?: Map<string, Element> };
    const seen = (w.seen ??= new Map<string, Element>());
    const thread = document.querySelector('.question-thread')!;
    const view = thread.getBoundingClientRect();
    const found: Record<string, { y: number; shown: boolean; same: boolean }> = {};
    for (const [id, text] of Object.entries(values)) {
      const cell = [...thread.querySelectorAll(`[data-result-id="${id}"] :is(dd, td)`)].find(
        (one) => one.textContent!.trim() === text,
      );
      if (!cell) continue;
      const box = cell.getBoundingClientRect();
      found[id] = {
        y: box.top - view.top,
        shown: box.bottom > view.top && box.top < view.bottom,
        same: (seen.get(id) ?? cell) === cell,
      };
      if (!seen.has(id)) seen.set(id, cell);
    }
    return found;
  }, VALUES);
}

/** The heading of every result in the report, there or still to come, as it is read; how far each
 * is; and where each stands in the thread. */
async function headings(page: Page) {
  return report(page).evaluate((box) => {
    const top = document.querySelector('.question-thread')!.getBoundingClientRect().top;
    return [...box.querySelectorAll<HTMLElement>('.report-result-head')].map((head) => ({
      text: head.querySelector('h3')!.textContent!,
      state: head.querySelector('.report-result-state')?.textContent ?? '',
      y: head.getBoundingClientRect().top - top,
    }));
  });
}

/** What a narrow or enlarged page must never do: scroll sideways, cut a figure, stack a short
 * name letter by letter, lay one thing over another. */
async function fits(page: Page) {
  const wrong = await page.evaluate(() => {
    const said: string[] = [];
    const root = document.scrollingElement!;
    if (root.scrollWidth > root.clientWidth) said.push('the page scrolls sideways');
    const thread = document.querySelector<HTMLElement>('.question-thread')!;
    if (thread.scrollWidth > thread.clientWidth) said.push('the thread scrolls sideways');
    for (const name of thread.querySelectorAll<HTMLElement>(
      '.stored-report dt, .current-calculation dt',
    )) {
      const box = name.getBoundingClientRect();
      const line = parseFloat(getComputedStyle(name).lineHeight);
      if (box.width && box.height / line > 2.2) said.push(`${name.textContent} is stacked`);
    }
    const figures = [...thread.querySelectorAll<HTMLElement>('.report-counts dd')];
    for (const figure of figures) {
      const range = document.createRange();
      range.selectNodeContents(figure);
      if (range.getClientRects().length > 1) said.push(`${figure.textContent} is broken`);
    }
    const boxes = [...thread.querySelectorAll('.report-counts > div')].map((one) =>
      one.getBoundingClientRect(),
    );
    boxes.forEach((a, i) =>
      boxes.slice(i + 1).forEach((b) => {
        const across = Math.min(a.right, b.right) - Math.max(a.left, b.left);
        const down = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
        if (across > 1 && down > 1) said.push('figures lie over one another');
      }),
    );
    // What is painted beside a result (a light, a fade) is laid within that result.
    for (const result of thread.querySelectorAll<HTMLElement>('.stored-report-result'))
      for (const one of result.querySelectorAll<HTMLElement>('*'))
        for (const painted of ['::before', '::after']) {
          const { content, position } = getComputedStyle(one, painted);
          if (content === 'none' || content === 'normal' || position !== 'absolute') continue;
          const placed = getComputedStyle(one).position === 'static' ? one.offsetParent : one;
          if (!result.contains(placed)) said.push(`${one.className}${painted} is laid outside`);
        }
    return said;
  });
  expect(wrong).toEqual([]);
}

/** How many lines the three counts take. */
const lines = (page: Page) =>
  page.locator('[data-result-id="counts"] dd').evaluateAll((all) => {
    const tops = all.map((one) => Math.round(one.getBoundingClientRect().top));
    return new Set(tops).size;
  });

// 1440 and 1089 leave the conversation 966 and 731 wide; then phones; then a 1440 by 1000
// page seen at 200% and 300%, and one 1280 by 1024 at 400% (WCAG 1.4.10).
const WINDOWS = [
  { width: 1440, height: 1000, wide: true },
  { width: 1089, height: 900, wide: true },
  { width: 390, height: 844, wide: false },
  { width: 360, height: 740, wide: false },
  { width: 320, height: 568, wide: false },
  { width: 720, height: 500, wide: true },
  { width: 480, height: 333, wide: true },
  { width: 320, height: 256, wide: false },
];
for (const { width, height, wide } of WINDOWS)
  for (const reversed of [false, true])
    test(`rows already read stay where they are, ${width} by ${height}, ${reversed ? 'last result first' : 'in order'}`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height });
      const c = await parcels(page);
      try {
        await c.begin();
        let before: Awaited<ReturnType<typeof places>> = {};
        // How much of the conversation is shown: what stands under it takes none of it later.
        const shown = () => page.locator('.question-thread').evaluate((box) => box.clientHeight);
        let high = 0;
        const still = async (when: string) => {
          await page.waitForTimeout(450);
          const now = await places(page);
          for (const [id, { y, shown }] of Object.entries(before)) {
            expect(now[id], `${id} ${when}`).toBeDefined();
            // One that came in under what a small page shows is not read there yet.
            if (shown) expect(Math.abs(now[id].y - y), `${id} ${when}`).toBeLessThan(1.5);
            expect(now[id].same, `${id} ${when} is drawn again`).toBe(true);
          }
          before = now;
          await fits(page);
        };
        for (const id of reversed ? IDS.toReversed() : IDS) {
          await c.arrive(id);
          await expect(report(page).locator(`[data-result-id="${id}"]`)).toBeVisible();
          await still(`as ${id} came`);
          high ||= await shown();
          if (before.counts && wide) expect(await lines(page)).toBe(1);
        }
        const status = report(page).locator('.report-status');
        await c.write();
        await expect(status).toHaveText('설명 준비 중');
        await still('while it was written');
        await c.complete();
        await expect(page.getByRole('region', { name: '설명' })).toBeVisible();
        await expect(status).toHaveText('결과 4개');
        await still('when it was complete');
        if (wide) expect(await lines(page)).toBe(1);
        expect(await shown()).toBeGreaterThanOrEqual(high - 1);

        // One of each, in the question's order whichever came first, and the same read again.
        const headings = () => report(page).locator('.report-result-head h3').allTextContents();
        const named = TITLES.map((title, i) => `0${i + 1}${title}`);
        expect(await headings()).toEqual(named);
        const drawn = await report(page).locator('table').allTextContents();
        await page.reload();
        await expect(page.getByRole('region', { name: '설명' })).toBeVisible();
        expect(await headings()).toEqual(named);
        expect(await report(page).locator('table').allTextContents()).toEqual(drawn);
        await fits(page);
      } finally {
        await c.clean();
      }
    });

test('the first result stands near the top once, and the reader is not led on from there', async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const c = await parcels(page);
  try {
    await c.begin();
    await c.arrive('counts');
    const thread = page.locator('.question-thread');
    const head = report(page).getByText('분석 결과', { exact: true });
    await expect(head).toBeVisible();
    const share = await thread.evaluate((box) => {
      const { top, height } = box.getBoundingClientRect();
      return (document.querySelector('.stored-report')!.getBoundingClientRect().top - top) / height;
    });
    expect(share).toBeLessThan(0.45);
    // What waits for the others is said there, and not a second time over the box.
    await expect(report(page).locator('.report-status')).toHaveText('4개 중 1개 완료');
    await expect(page.locator('.conversation-progress')).toHaveCount(0);
    const at = await thread.evaluate((box) => box.scrollTop);
    for (const id of ['urgency', 'top', 'ranks'] as const) await c.arrive(id);
    await c.write();
    await c.complete();
    await expect(page.getByRole('region', { name: '설명' })).toBeAttached();
    expect(await thread.evaluate((box) => box.scrollTop)).toBe(at);
    // The end is one press away, and followed again from then on.
    await page.getByRole('button', { name: '맨 아래로' }).click();
    await expect(page.getByRole('button', { name: '맨 아래로' })).toHaveCount(0);
    const left = await thread.evaluate(
      (box) => box.scrollHeight - box.clientHeight - box.scrollTop,
    );
    expect(left).toBeLessThan(2);
  } finally {
    await c.clean();
  }
});

// Each has its place from when the question is taken apart, and comes in there: the counts, asked
// first, take longest of the three here.
for (const { width, height } of [
  { width: 1366, height: 850 },
  { width: 720, height: 500 },
  { width: 390, height: 844 },
])
  test(`every result has its place before it comes, and comes in there, ${width} by ${height}`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height });
    const c = await parcels(page);
    try {
      await c.begin();
      const status = report(page).locator('.report-status');
      await expect(status).toHaveText('4개 계산 중');
      const waiting = [
        '고유 손님 수, 늦은 배송 수, 조사 기록 수를 각각 구해 주세요',
        '조사 기록을 급한 정도별로 나누어 각각의 건수를 보여 주세요',
        '조사 기록마다 불편 지수에 급한 정도의 배수를 곱한 보상 점수를 계산해 상위 5개를 손님 번호, 배송 번호, 조사 번호, 급한 정도, DRS, DIX, RPS와 함께 보여 주세요',
        'RPS 순위와 DIX만으로 매긴 순위의 상위 5개에 한 번이라도 든 배송에 대해 두 점수와 각각의 전체 순위를 비교하고, 두 상위 5개에 공통으로 든 배송의 수를 보여 주세요',
      ];
      const said = (done: ResultId[]) => {
        const last = done.length === IDS.length;
        return IDS.map((id, i) => ({
          text: `0${i + 1}${done.includes(id) ? TITLES[i] : waiting[i]}`,
          state: last ? '' : done.includes(id) ? '완료' : '계산 중',
        }));
      };
      const read = async () => (await headings(page)).map(({ text, state }) => ({ text, state }));
      expect(await read()).toEqual(said([]));
      // Nothing else says that they are worked out: neither a strip over the box, nor a list of
      // what each is held to, which waits folded.
      await expect(page.locator('.conversation-progress')).toHaveCount(0);
      await expect(page.locator('.current-calculation dl').first()).toBeHidden();
      await expect(report(page).locator('[data-result-id]')).toHaveCount(0);
      // One line each, however long the question of it is.
      const lines = await report(page)
        .locator('.report-result-head')
        .evaluateAll((all) => all.map((one) => Math.round(one.getBoundingClientRect().height)));
      expect(new Set(lines).size, `heights ${lines.join(', ')}`).toBe(1);
      await fits(page);

      const done: ResultId[] = [];
      let before: Awaited<ReturnType<typeof places>> = {};
      for (const id of ['urgency', 'top', 'counts', 'ranks'] as const) {
        const stood = await headings(page);
        await c.arrive(id);
        await expect(report(page).locator(`[data-result-id="${id}"]`)).toBeVisible();
        done.push(id);
        await page.waitForTimeout(450);
        expect(await read()).toEqual(said(done));
        // With nothing read yet, neither its own heading moves nor one before it; from then on
        // what is read does not.
        if (done.length === 1)
          (await headings(page))
            .slice(0, IDS.indexOf(id) + 1)
            .forEach(({ y }, i) => expect(Math.abs(y - stood[i].y)).toBeLessThan(0.6));
        const now = await places(page);
        for (const [each, { y, shown }] of Object.entries(before)) {
          if (shown) expect(Math.abs(now[each].y - y), `${each} as ${id} came`).toBeLessThan(1.5);
          expect(now[each].same, `${each} is drawn again as ${id} came`).toBe(true);
        }
        before = now;
        await fits(page);
      }
      await c.write();
      await c.complete();
      await expect(status).toHaveText('결과 4개');
      expect(await read()).toEqual(said(done));
    } finally {
      await c.clean();
    }
  });

test('a single calculation is its answer, with no place among others', async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 850 });
  const c = await parcels(page);
  try {
    const [counts] = c.results;
    const alone = { ...counts, parent_id: '' };
    c.setQuestions([c.root, { ...alone, status: 'running', answer: null, revision: 1 }]);
    await c.progress({ question_ids: [counts.id] });
    await page.waitForTimeout(700);
    await expect(report(page)).toHaveCount(0);
    await expect(page.locator('[data-place]')).toHaveCount(0);
    c.setQuestions([c.root, alone]);
    await c.emit({
      type: 'result_ready',
      turn_id: c.root.id,
      part_id: counts.id,
      call_id: 'calculation',
      index: 0,
      of: 1,
      ready_at: new Date().toISOString(),
      elapsed_ms: 2000,
      question: alone,
    });
    await expect(page.locator('[data-result-id="counts"]')).toBeVisible();
    await expect(report(page)).toHaveCount(0);
    await expect(page.locator('.report-result-state')).toHaveCount(0);
  } finally {
    await c.clean();
  }
});

test('what the figures are read with stays a line over the results, unless it was opened', async ({
  page,
}) => {
  await page.setViewportSize({ width: 360, height: 740 });
  const c = await parcels(page);
  try {
    await c.begin();
    const basis = page.locator('.current-calculation');
    // What all four are held to, while none is there yet.
    await expect(basis.locator('summary')).toHaveText(
      '계산 기준지연 이력 있음 · 지연 반복 점수 1.5 초과',
    );
    await expect(basis.locator('dl').first()).toBeHidden();
    await basis.locator('summary').click();
    await expect(basis.locator('dl').first()).toBeVisible();
    // A name and its value on one line, in the same two columns while it runs and after.
    const rows = await basis.locator('dl > div').evaluateAll((all) =>
      all.slice(0, 2).map((row) => {
        const [name, value] = [...row.children].map((one) => one.getBoundingClientRect());
        return Math.abs(name.top - value.top) < 2 && value.left >= name.right;
      }),
    );
    expect(rows).toEqual([true, true]);
    await basis.locator('summary').click();
    await c.arrive('counts');
    await expect(basis.locator('dl').first()).toBeHidden();
    // Of the one there is, not as though all four were held to it.
    await expect(basis.locator('summary')).toHaveText('계산 기준결과 01 · 지연 이력 = 있음');
    const folded = (await basis.boundingBox())!.height;
    expect(folded).toBeLessThan(80);

    await basis.locator('summary').click();
    await expect(basis.locator('dl').first()).toBeVisible();
    for (const id of ['urgency', 'top', 'ranks'] as const) await c.arrive(id);
    await expect(basis.locator('dl').first()).toBeVisible();
    await basis.locator('summary').click();
    await c.write();
    await c.complete();
    await expect(page.getByRole('region', { name: '설명' })).toBeAttached();
    await expect(basis.locator('dl').first()).toBeHidden();
    // Nothing of its tallest is left as room under it.
    await expect.poll(async () => (await basis.boundingBox())!.height).toBeLessThan(80);
  } finally {
    await c.clean();
  }
});

test('a wide list opens on the columns the question named, and gives all of them back', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  const c = await parcels(page);
  try {
    await c.begin();
    await c.arrive('top');
    const top = report(page).locator('[data-result-id="top"]');
    const names = () => top.locator('th').allTextContents();
    expect(await names()).toEqual([
      '손님 번호',
      '배송 번호',
      '조사 번호',
      '급한 정도',
      '지연 반복 점수 (DRS)',
      '불편 지수 (DIX)',
      '보상 점수 (RPS)',
    ]);
    await top.getByRole('button', { name: '전체 열 9개' }).click();
    expect((await names()).slice(0, 6)).toEqual([
      '손님 번호',
      '손님 번호 이름',
      '배송 번호',
      '조사 번호',
      '급한 정도',
      'Weather log ref',
    ]);
    // Its reader's choice, and the question it was asked with, stand through completion.
    await top.getByRole('button', { name: `‘${TITLES[2]}’의 질문 원문` }).click();
    await expect(top.getByText(/^전체 기간을 대상으로, 지연 이력이 있고/)).toBeVisible();
    for (const id of ['counts', 'urgency', 'ranks'] as const) await c.arrive(id);
    await c.write();
    await c.complete();
    await expect(page.getByRole('region', { name: '설명' })).toBeAttached();
    expect(await names()).toHaveLength(9);
    await expect(top.getByText(/^전체 기간을 대상으로, 지연 이력이 있고/)).toBeVisible();
  } finally {
    await c.clean();
  }
});

/** Everything the page gives its reader: seen, copied, printed or read out. */
async function given(page: Page) {
  const seen = await page.locator('body').evaluate((body) => body.textContent ?? '');
  const copied = await page.evaluate(() => {
    getSelection()!.selectAllChildren(document.body);
    const text = getSelection()!.toString();
    getSelection()!.removeAllRanges();
    return text;
  });
  const told = await page.locator('body').ariaSnapshot();
  await page.emulateMedia({ media: 'print' });
  const printed = await page.locator('body').evaluate((body) => body.innerText);
  await page.emulateMedia({ media: null });
  return [seen, copied, told, printed].join('\n');
}

const WITHDRAWN: [string, (part: Part) => Part][] = [
  ['its reader may no longer read it', (p) => ({ ...p, answer: null, withheld: 'access.tables' })],
  ['it was stopped', (p) => ({ ...p, status: 'cancelled', answer: null, cancel_requested: true })],
  ['it is being asked again', (p) => ({ ...p, status: 'running', answer: null })],
  [
    'it could not be confirmed after all',
    (p) => ({
      ...p,
      status: 'not_answerable',
      answer: {
        ...(p.answer as object),
        status: 'not_answerable',
        rows: [],
        columns: [],
        refusal: { code: 'review.unresolved_empty', params: {}, text: '확인하지 못했습니다.' },
      },
    }),
  ],
];
for (const [why, withdraw] of WITHDRAWN)
  test(`a result shown while others are counted leaves at once when ${why}`, async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 1000 });
    const c = await parcels(page);
    try {
      await c.begin();
      await c.arrive('counts');
      await c.arrive('top');
      await expect(report(page).getByText('C-2043')).toBeVisible();
      expect(await given(page)).toContain('C-2043');
      // By now it has been read as settled, and is not asked for again by itself.
      await page.waitForTimeout(700);
      const gone = { ...withdraw(c.results.find(({ id }) => id === 'top')!), revision: 3 };
      c.read([gone]);
      await again(page);
      await expect(page.getByText('C-2043')).toHaveCount(0);
      for (const value of ['C-2043', '365.888', 'W-311', '정기 손님'])
        expect(await given(page)).not.toContain(value);
      // The others stay as they were, but where what the reader may see has changed: then all
      // that was told before is let go, and waits to be told again.
      if (!('withheld' in gone))
        await expect(report(page).locator('[data-result-id="counts"] dd').first()).toHaveText(
          '398',
        );
      // One that is worked out again, or looked over, has its place; one withdrawn or stopped
      // leaves nothing of itself, not even what it asked.
      const place = page.locator('[data-place="top"]');
      if ('withheld' in gone || gone.status === 'cancelled') {
        await expect(place).toHaveCount(0);
        expect(await given(page)).not.toContain('불편 지수에 급한 정도의 배수를 곱한');
      } else await expect(place).toContainText(gone.status === 'running' ? '계산 중' : '확인 중');
    } finally {
      await c.clean();
    }
  });

/** A part is checked before it is settled, which its reader may open under the results. */
async function check(page: Page, c: Awaited<ReturnType<typeof parcels>>, id: ResultId) {
  const at = new Date().toISOString();
  const ref = { part_id: id, call_id: 'calculation', preview_id: `run-${id}`, ready_at: at };
  const part = c.results.find((one) => one.id === id)!;
  const told = {
    ...part,
    status: 'running',
    answer: null,
    step: 'evidence',
    revision: 4,
    calculation_preview: {
      id: ref.preview_id,
      revision: 4,
      created_at: at,
      observed_at: at,
      expires_at: new Date(Date.now() + 60_000).toISOString(),
      answer: part.answer,
    },
  };
  const checked = {
    type: 'calculation_ready',
    turn_id: c.root.id,
    elapsed_ms: 1000,
    question: told,
    ...ref,
  };
  c.read([told]);
  await c.progress({ calculation_previews: [ref] });
  await c.emit(checked);
  const folded = page.locator('details.agent-checked-calculations');
  await expect(folded).toBeVisible();
  await page.waitForTimeout(450);
  return { part, told, checked, folded };
}

const down = (page: Page, by: number) =>
  page.locator('.question-thread').evaluate((box, far) => box.scrollBy(0, far), by);

// Its lines are opened by a reader who then goes on a little, or who had to go down to them:
// without them the thread is too short for where it stands.
for (const { height, scrolled } of [
  { height: 1000, scrolled: 'after' },
  { height: 800, scrolled: 'before' },
])
  test(`what was only checked so far is no result yet, and is gone when it is taken back, scrolled ${scrolled}`, async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1440, height });
    const c = await parcels(page);
    try {
      await c.begin();
      await c.arrive('counts');
      const { part, told, checked, folded } = await check(page, c, 'urgency');
      if (scrolled === 'before') await down(page, 1000);
      await folded.locator('summary').click();
      await expect(folded.getByText('134', { exact: true })).toBeVisible();
      if (scrolled === 'after') await down(page, 5);
      // It is told apart from the answer's results, which are those settled for good.
      await expect(page.locator('.stored-report [data-result-id]')).toHaveCount(1);
      await page.waitForTimeout(450);
      const before = await places(page);

      c.read([{ ...told, revision: 5, calculation_preview: null }]);
      await c.progress({ calculation_previews: [] });
      // Told again by a stream that went over what it had said, it does not come back.
      await c.emit(checked);
      await expect(folded).toHaveCount(0);
      for (const value of ['134', '아주 급함']) expect(await given(page)).not.toContain(value);
      // What stood under the row is gone, and the thread is shorter: the row is put back at once.
      const moved = async () => Math.abs((await places(page)).counts.y - before.counts.y);
      await expect.poll(moved).toBeLessThan(1.5);
      expect((await places(page)).counts.same).toBe(true);

      // Settled, it is one of them, once.
      part.revision = 6;
      await c.arrive('urgency');
      await expect(report(page).getByText('134', { exact: true })).toHaveCount(1);
    } finally {
      await c.clean();
    }
  });

// The thread ends sooner as the lines go, and is longer again as the result comes in, both of them
// before the next frame.
test('one settled over what is read, as its checked lines under it go, moves nothing', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  const c = await parcels(page);
  try {
    await c.begin();
    await c.arrive('urgency');
    const { part, folded } = await check(page, c, 'counts');
    await folded.locator('summary').click();
    await expect(folded.getByText('398', { exact: true })).toBeVisible();
    await down(page, 100);
    await page.waitForTimeout(450);
    const before = await places(page);
    part.revision = 6;
    await c.progress({ calculation_previews: [] });
    await c.arrive('counts');
    await expect(report(page).getByText('398', { exact: true })).toBeVisible();
    await expect(folded).toHaveCount(0);
    const moved = async () => Math.abs((await places(page)).urgency.y - before.urgency.y);
    await expect.poll(moved).toBeLessThan(1.5);
    expect((await places(page)).urgency.same).toBe(true);
  } finally {
    await c.clean();
  }
});

test('results whose turn failed or was stopped keep only what is still theirs to show', async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const c = await parcels(page);
  try {
    await c.begin();
    await c.arrive('ranks');
    await expect(report(page).getByText('D-6117')).toBeVisible();
    await expect(page.locator('[data-place]')).toHaveCount(3);
    // The turn is stopped before the others: what it had only told of is not an answer.
    c.setQuestions([
      { ...c.root, status: 'cancelled', cancel_requested: true },
      c.split,
      ...c.results.map((part) => ({ ...part, status: 'cancelled', answer: null })),
    ]);
    await c.progress({ status: 'cancelled', cancel_requested: true, current_plans: [] });
    await expect(page.getByText('D-6117')).toHaveCount(0);
    await expect(page.locator('[data-place]')).toHaveCount(0);
    expect(await given(page)).not.toContain('259.02');
  } finally {
    await c.clean();
  }
});

test('one part failing leaves the others in the report, each saying what became of it', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  const c = await parcels(page);
  try {
    await c.begin();
    for (const id of ['counts', 'urgency'] as ResultId[]) await c.arrive(id);
    const failed = c.results.map((part) =>
      part.id === 'top'
        ? { ...part, status: 'failed', answer: null, error: '조회하지 못했습니다.' }
        : part,
    );
    await c.arrive('ranks');
    await c.write();
    await c.complete(failed);
    await expect(page.getByRole('region', { name: '설명' })).toBeAttached();
    const heads = await report(page).locator('.report-result-head h3').allTextContents();
    expect(heads.map((text) => text.slice(0, 2))).toEqual(['01', '02', '03', '04']);
    await expect(report(page).locator('[data-result-id="top"] table')).toHaveCount(0);
    await expect(report(page).locator('[data-result-id="ranks"] table')).toBeVisible();
    // How many there are is not said for an answer that is not whole.
    await expect(report(page).locator('.report-status')).toHaveCount(0);
  } finally {
    await c.clean();
  }
});
