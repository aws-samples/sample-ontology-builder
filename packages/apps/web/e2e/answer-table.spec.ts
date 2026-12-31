import { expect, test, type Page } from '@playwright/test';
import { oneAnswer } from './one-answer';

// How an answer's table is laid out. On a phone its card is no wider than the conversation,
// whatever the table is, and the first figure is in sight beside a long name.

const NAME = 'e2e answer table';
let id = '';
test.beforeEach(async ({ request }) => {
  const made = await request.post('/api/projects', { data: { name: NAME, description: '' } });
  id = (await made.json()).id;
});
test.afterEach(async ({ request }) => {
  await request.delete(`/api/projects/${id}`, { data: { confirm: NAME } });
});

for (const width of [390, 320]) {
  test(`a wide table scrolls in its own frame at ${width}px, its card and buttons in sight`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 844 });
    await oneAnswer(page, id, {
      question: '8월 매장별 매출과 전월 대비 증감',
      message: '**성수 본점**의 매출이 가장 높습니다.',
      columns: ['매장', '매출(원)', '전월 대비 증감(원)', '증감률', '주문 수'],
      types: ['varchar', 'bigint', 'bigint', 'double', 'bigint'],
      readings: ['', 'number', 'number', 'percent', 'number'],
      figures: 4,
      rows: [
        ['성수 본점', '184200000', '12100000', '0.0703', '3120'],
        ['해운대 마린시티 플래그십 스토어', '142850000', '-9440000', '-0.062', '2214'],
      ],
    });
    const table = page.getByRole('region', { name: '결과 표' });
    await expect(table).toBeVisible();
    const seen = await page.locator('.question-thread').evaluate((thread) => {
      const right = (selector: string) =>
        thread.querySelector(selector)!.getBoundingClientRect().right;
      const edge = thread.getBoundingClientRect().left + thread.clientWidth;
      return {
        sideways: thread.scrollWidth - thread.clientWidth,
        card: edge - right('.qa-card'),
        lastButton: right('.qa-card') - right('.answer-footer button:last-of-type'),
        figure:
          right('.result-scroll') - right('.result-table tbody tr:last-child td:nth-child(2)'),
      };
    });
    expect(seen.sideways).toBe(0);
    expect(seen.card).toBeGreaterThanOrEqual(0);
    expect(seen.lastButton).toBeGreaterThan(0);
    // Whole, and clear of the fade that says the table goes on.
    expect(seen.figure).toBeGreaterThan(width === 390 ? 48 : 0);
    // The rest of the table is reached in its frame.
    await table.evaluate((node) => node.scrollTo({ left: node.scrollWidth }));
    await expect(page.getByRole('cell', { name: '2,214' })).toBeInViewport({ ratio: 0.95 });
  });
}

test('each column of a table lines up with its name, on the left and on the right', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await oneAnswer(page, id, {
    question: '8월 매장별 매출',
    message: '**성수 본점**의 매출이 가장 높습니다.',
    columns: ['매장', '매출(원)', '주문 수'],
    types: ['varchar', 'bigint', 'bigint'],
    readings: ['', 'number', 'number'],
    figures: 2,
    rows: [
      ['성수 본점', '184200000', '3120'],
      ['제주 애월점', '41200000', '702'],
    ],
  });
  await expect(page.getByRole('region', { name: '결과 표' })).toBeVisible();
  const edges = await page.locator('.result-table').evaluate((table) => {
    const text = (cell: Element) => {
      const words = document.createTreeWalker(cell, NodeFilter.SHOW_TEXT).nextNode()!;
      const range = document.createRange();
      range.selectNodeContents(words);
      return range.getBoundingClientRect();
    };
    const [head, first] = [...table.querySelectorAll('tr')].map((row) =>
      [...row.children].map(text),
    );
    return head.map((name, column) =>
      column ? first[column].right - name.right : first[column].left - name.left,
    );
  });
  for (const apart of edges) expect(Math.abs(apart)).toBeLessThan(0.6);
});

const STORES = ['성수 본점', '해운대 마린시티 플래그십 스토어', '전주 한옥마을점', '제주 애월점'];
for (const [figures, held] of [
  [1, 'fills a small card'],
  [4, 'makes its card as wide as it is'],
  [14, 'scrolls in a card as wide as the conversation'],
] as const)
  test(`a table of ${figures} figures ${held}, whose width never changes`, async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    // Every width the card has had since it was first drawn.
    await page.addInitScript(() => {
      const widths = new Set<number>();
      Object.assign(window, { widths });
      const look = () => {
        const card = document.querySelector<HTMLElement>('.qa-card');
        if (card) widths.add(card.offsetWidth);
        requestAnimationFrame(look);
      };
      look();
    });
    const names = Array.from({ length: figures }, (_, i) => `지표 ${i + 1}`);
    await oneAnswer(page, id, {
      question: '8월 매장별 지표',
      message: '**성수 본점**이 가장 높습니다.',
      columns: ['매장', ...names],
      types: ['varchar', ...names.map(() => 'bigint')],
      readings: ['', ...names.map(() => 'number')],
      figures,
      rows: STORES.map((store, i) => [store, ...names.map((_, n) => String(3120 - i * 400 - n))]),
      // Said under the table, in more words than a small card has room for on a line.
      more: { engine: 'direct' },
    });
    const table = page.getByRole('region', { name: '결과 표' });
    await expect(table).toBeVisible();
    await expect(page.locator('.answer-engine')).toBeVisible();
    const seen = await page.locator('.qa-card').evaluate((card) => {
      const at = (node: Element) => node.getBoundingClientRect();
      const table = card.querySelector('.result-scroll')!;
      return {
        card: at(card).width,
        room: at(card.parentElement!).width,
        left: at(table).left - at(card).left,
        right: at(card).right - at(table).right,
        beyond: table.scrollWidth - table.clientWidth,
        footer: at(card).right - at(card.querySelector('.answer-footer')!).right,
      };
    });
    // As far from the card's one side as from its other, and what is said ends where it does.
    expect(Math.abs(seen.right - seen.left)).toBeLessThan(1);
    expect(Math.abs(seen.right - seen.footer)).toBeLessThan(1);
    if (figures === 1) expect(seen.card).toBe(480);
    else if (figures === 4) {
      expect(seen.card).toBeGreaterThan(600);
      expect(seen.card).toBeLessThan(seen.room - 40);
    } else expect(Math.abs(seen.card - seen.room)).toBeLessThan(1);
    expect(seen.beyond > 1).toBe(figures === 14);
    const widths = await page.evaluate(() => [
      ...(window as unknown as { widths: Set<number> }).widths,
    ]);
    expect(widths).toHaveLength(1);
  });

/** The dates on the screen that a line break splits. */
const splitDates = (page: Page) =>
  page.evaluate(() => {
    const split: string[] = [];
    const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    while (walk.nextNode()) {
      const words = walk.currentNode as Text;
      for (const date of words.data.matchAll(/\d{4}-\d{2}-\d{2}/g)) {
        const range = document.createRange();
        range.setStart(words, date.index);
        range.setEnd(words, date.index + date[0].length);
        const rows = new Set([...range.getClientRects()].map((box) => Math.round(box.bottom)));
        if (rows.size > 1) split.push(words.data);
      }
    }
    return split;
  });

test('no date goes on to a second line on a narrow screen, in a table or in its notes', async ({
  page,
}) => {
  await oneAnswer(page, id, {
    question: '최근 사흘 매출',
    message: '**8월 29일**의 매출이 가장 높습니다.',
    columns: ['날짜', '매출(원)', '전월 같은 날 대비 주문 수'],
    types: ['varchar', 'bigint', 'bigint'],
    readings: ['', 'number', 'number'],
    figures: 2,
    rows: [
      ['2026-08-29', '184200000', '3120'],
      ['2026-08-28', '142850000', '2214'],
      ['2026-08-27', '98110000', '1893'],
    ],
    more: {
      notes: [
        {
          code: 'period.covered_until',
          params: { start: '2026-08-01', newest: '2026-08-29' },
          text: '데이터가 2026-08-29까지만 있어 2026-08-01~2026-08-29의 값입니다.',
        },
      ],
    },
  });
  const over = page.locator('.answer-availability');
  await expect(over).toContainText('2026-08-01~2026-08-29');
  await page.locator('.answer-notes-toggle').click();
  await expect(page.locator('.answer-notes-body')).toContainText('2026-08-01~2026-08-29');
  for (let width = 430; width >= 320; width -= 10) {
    await page.setViewportSize({ width, height: 844 });
    expect(await splitDates(page)).toEqual([]);
  }
});

test('a table is headed by words, where its query names what it shows for itself', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await oneAnswer(page, id, {
    question: '8월 매장별 신규 고객과 그 비율',
    message: '**성수 본점**에 신규 고객이 가장 많습니다.',
    columns: ['shop_nm', 'new_cnt', 'rate_pct'],
    types: ['varchar', 'bigint', 'double'],
    readings: ['', 'number', 'number'],
    figures: 2,
    rows: [
      ['성수 본점', '312', '10.4'],
      ['제주 애월점', '41', '5.8'],
    ],
    more: {
      engine: 'ontop',
      spec: null,
      headings: { shop_nm: '매장', new_cnt: '신규 고객 수', rate_pct: '신규 비율 (%)' },
    },
  });
  const table = page.getByRole('region', { name: '결과 표' });
  await expect(table.getByRole('columnheader')).toHaveText([
    '매장',
    '신규 고객 수',
    '신규 비율 (%)',
  ]);
  await expect(page.locator('.question-thread')).not.toContainText(/shop_nm|new_cnt|rate_pct/);
  if (process.env.SHOT) await page.screenshot({ path: process.env.SHOT });
});
