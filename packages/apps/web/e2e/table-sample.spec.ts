import { expect, test } from '@playwright/test';
import { showcase } from './showcase';

for (const width of [1440, 390]) {
  test(`a table sample runs edited SQL and keeps results inside its dialog at ${width}px`, async ({
    page,
    request,
  }) => {
    const name = 'e2e table sample';
    const made = await request.post('/api/projects', { data: { name } });
    const { id } = await made.json();
    const sent: { database: string; table: string; sql: string }[] = [];
    try {
      await showcase(page, id);
      await page.route(`**/api/projects/${id}/sources/s1/sample`, (route) => {
        const body = route.request().postDataJSON();
        sent.push(body);
        return route.fulfill({
          json: {
            sql: body.sql,
            columns: ['id', 'name', 'amount'],
            rows: Array.from({ length: 100 }, (_, i) => [
              String(i),
              `Sample ${i}`,
              i ? '123.50' : null,
            ]),
            types: ['bigint', 'varchar', 'decimal(18,2)'],
            scanned_bytes: 2048,
            billing_known: true,
            elapsed_ms: 180,
            truncated: true,
          },
        });
      });
      await page.setViewportSize({ width, height: 900 });
      await page.goto(`/projects/${id}?open=databases`);
      await page.getByRole('button', { name: '분석·지식 보기' }).click();
      await page.getByRole('tab', { name: '테이블', exact: true }).click();
      const askButton = page.getByRole('button', { name: '이 테이블로 물어보기' });
      await expect(askButton).toBeVisible();
      await expect(page.getByRole('textbox', { name: '물어볼 질문' })).toHaveCount(0);
      await askButton.click();
      const askDialog = page.getByRole('dialog', { name: '이 테이블로 물어보기' });
      await expect(askDialog.getByRole('textbox', { name: '물어볼 질문' })).toBeVisible();
      expect(await askDialog.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
      await page.screenshot({ path: `../../../docs/local/ui-review/table-ask-${width}.png` });
      await page.keyboard.press('Escape');
      await expect(askDialog).not.toBeVisible();
      await expect(askButton).toBeFocused();
      // The sample is the table's own tab, run in place: its SQL folded to one line,
      // opened to read or edit it, nothing sent until it is run.
      await page.getByRole('tab', { name: '샘플 데이터' }).click();
      const panel = page.locator('.explorer-panel[data-view="sample"]');
      await panel.locator('.table-sample-sql summary').click();
      expect(sent).toHaveLength(0);
      const editor = panel.getByRole('textbox', { name: '샘플 SQL' });
      await expect(editor).toHaveValue(/LIMIT 100/);
      const sql = await editor.inputValue();
      await panel.getByRole('button', { name: '실행', exact: true }).click();
      await expect(panel.getByRole('table')).toBeVisible();
      await expect(panel.getByText('앞 100행만 표시합니다.')).toBeVisible();
      expect(sent).toHaveLength(1);
      expect(sent[0].sql).toBe(sql);
      if (width > 900) {
        // Wide, the rows scroll in their own frame: the editor above stays where it is.
        // (Narrow, the tab is one page that scrolls with the window.)
        const grid = panel.locator('.table-sample-scroll');
        const before = await editor.boundingBox();
        await grid.hover();
        await page.mouse.wheel(0, 1000);
        await expect.poll(() => grid.evaluate((el) => el.scrollTop)).toBeGreaterThan(0);
        expect(await editor.boundingBox()).toEqual(before);
      }
      // The rows stay inside the source's window: a wide table scrolls in its frame.
      const window = page.getByRole('dialog', { name: 'Shop warehouse' });
      expect(await window.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
      expect(
        await panel
          .locator('.table-sample-scroll')
          .evaluate((el) => el.getBoundingClientRect().right <= window.innerWidth + 1),
      ).toBe(true);
      await page.screenshot({ path: `../../../docs/local/ui-review/table-sample-${width}.png` });
    } finally {
      expect((await request.delete(`/api/projects/${id}`, { data: { confirm: name } })).ok()).toBe(
        true,
      );
    }
  });
}
