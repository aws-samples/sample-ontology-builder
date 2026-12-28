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
