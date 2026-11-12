import { knowledgeDeck } from './conversation-navigation';
import { expect, test } from '@playwright/test';
import { showcase } from './showcase';

const reference = (i: number) => ({
  id: `case-${i}`,
  revision: 1,
  title: `지난주 결제 사용자 수를 채널별로 알려 주세요 ${i}`,
  question: `지난주 결제 사용자 수를 채널별로 알려 주세요 ${i}`,
  suite: 'default',
  reference_source: 'business',
  archived: false,
  checks: [{ kind: 'sql_result', value: 'SELECT channel, count(*) FROM shop.sales GROUP BY 1' }],
  tables: ['shop.sales'],
  knowledge_refs: [],
  created_at: '2026-10-01T00:00:00Z',
  updated_at: '2026-10-01T00:00:00Z',
});

for (const width of [1440, 390]) {
  test(`reference cases: search keeps focus, pages and run settings fit at ${width}px`, async ({
    page,
    request,
  }) => {
    const name = `e2e evaluation cases ${width}`;
    const made = await request.post('/api/projects', { data: { name } });
    const projectId = (await made.json()).id;
    try {
      await showcase(page, projectId);
      await page.route(`**/api/projects/${projectId}/evaluations/cases**`, async (route) => {
        const url = new URL(route.request().url());
        const words = url.searchParams.get('words') ?? '';
        const before = url.searchParams.get('before');
        await new Promise((r) => setTimeout(r, 150));
        const all = Array.from({ length: 12 }, (_, i) => reference(i + 1)).filter((c) =>
          c.title.includes(words),
        );
        await route.fulfill({
          json: before
            ? { cases: all.slice(8), total: all.length }
            : { cases: all.slice(0, 8), next: all.length > 8 ? 'p2' : null, total: all.length },
        });
      });
      await page.route(`**/api/projects/${projectId}/evaluations/runs`, (route) =>
        route.fulfill({ json: { runs: [] } }),
      );
      await page.setViewportSize({ width, height: 900 });
      await page.goto(`/projects/${projectId}`);
      // The deck lives in the conversation sidebar (its drawer on a narrow screen).
      await knowledgeDeck(page);
      await page.getByRole('button', { name: '지식 그래프 보기', exact: true }).click();
      await page
        .getByRole('dialog', { name: '지식 그래프', exact: true })
        .getByRole('button', { name: '지식 평가', exact: true })
        .click();
      const dialog = page.getByRole('dialog', { name: '지식 평가', exact: true });
      await expect(dialog.getByText(reference(1).title)).toBeVisible();
      const content = dialog.locator('.evaluation-tab-content');

      // Typing keeps the search box mounted and focused while the list reloads.
      const search = dialog.getByRole('searchbox', { name: '질문·묶음 검색' });
      await search.click();
      await page.keyboard.type('채널별로', { delay: 120 });
      await expect(search).toBeFocused();
      await expect(search).toHaveValue('채널별로');
      await page.keyboard.press('Backspace');
      await expect(search).toBeFocused();
      await expect(search).toHaveValue('채널별');
      await search.fill('');

      // A compact pager in the middle of the list, not buttons pinned to its edges.
      const pager = dialog.getByRole('navigation', { name: '기준 질문 페이지' });
      await expect(pager.getByText('1 / 2')).toBeVisible();
      await expect(pager.getByRole('button', { name: '이전' })).toBeDisabled();
      const box = (await content.boundingBox())!;
      const pagerBox = (await pager.boundingBox())!;
      const pagerItems = await pager.evaluate((el) => {
        const r = [...el.children].map((c) => c.getBoundingClientRect());
        return { left: r[0].left, right: r[r.length - 1].right };
      });
      expect(pagerItems.right - pagerItems.left).toBeLessThan(320);
      const middle = (pagerItems.left + pagerItems.right) / 2;
      expect(Math.abs(middle - (box.x + box.width / 2))).toBeLessThan(24);
      expect(pagerBox.width).toBeGreaterThan(0);

      // The run settings sit inside the scroll area, every label whole.
      const launch = dialog.getByRole('region', { name: '평가 실행 설정' });
      await launch.scrollIntoViewIfNeeded();
      const inner = await content.evaluate((el) => {
        const r = el.getBoundingClientRect();
        const style = getComputedStyle(el);
        return {
          left: r.left + parseFloat(style.paddingLeft),
          right: r.left + el.clientWidth - parseFloat(style.paddingRight),
          overflowX: el.scrollWidth - el.clientWidth,
        };
      });
      expect(inner.overflowX).toBeLessThanOrEqual(0);
      for (const name of ['평가할 모델', '비교할 모델', '실행 전체 스캔 예산 (GiB)']) {
        const label = launch.getByText(name, { exact: true });
        const r = (await label.boundingBox())!;
        expect(r.x).toBeGreaterThanOrEqual(inner.left);
        expect(r.x + r.width).toBeLessThanOrEqual(inner.right + 1);
      }
      expect(await dialog.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
      await content.evaluate((el) => el.scrollTo(0, el.scrollHeight));
      await page.screenshot({
        path: `../../../docs/local/ui-review/evaluation-cases-${width}.png`,
      });

      // The next page, then back.
      await pager.getByRole('button', { name: '다음' }).click();
      await expect(pager.getByText('2 / 2')).toBeVisible();
      await expect(pager.getByRole('button', { name: '다음' })).toBeDisabled();
      await pager.getByRole('button', { name: '이전' }).click();
      await expect(pager.getByText('1 / 2')).toBeVisible();
    } finally {
      expect(
        (await request.delete(`/api/projects/${projectId}`, { data: { confirm: name } })).ok(),
      ).toBe(true);
    }
  });
}
