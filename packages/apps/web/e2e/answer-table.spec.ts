import { expect, test } from '@playwright/test';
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
